"""Build and time K-Reach or VCRea+ on frozen, interleaved threshold queries."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
from workload import workload_spec

METHODS = ("kreach", "vcrea-plus")
MEMORY_BYTES = 48 * 2**30
FLAGS = ["-O3", "-std=c++17"]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def executable(method):
    if method not in METHODS:
        raise ValueError(f"unknown method: {method}")
    sources = ([HERE/"kreach/mixed.cpp", HERE/"kreach/kreach.cpp"] if method == "kreach"
               else [HERE/"cover/labels.cpp", HERE/"cover/label_row.hpp"])
    sources.append(HERE.parent/"benchmark_metrics.hpp")
    compiler = subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip()
    hashes = {str(p.relative_to(ROOT)): digest(p) for p in sources}
    build = dict(compiler=compiler, flags=FLAGS, sources=hashes)
    key = hashlib.sha256(json.dumps(build, sort_keys=True).encode()).hexdigest()
    cache = ROOT/"cache"/"mixed-query"/key
    cache.mkdir(parents=True, exist_ok=True)
    binary = cache/method
    if not binary.exists():
        with TemporaryDirectory(dir=cache) as tmp:
            staged = Path(tmp)/method
            subprocess.run(["g++", *FLAGS, sources[0], "-o", staged], check=True)
            staged.replace(binary)
    return binary, build


def run(graph, method, cpu, dest, pair):
    dest = Path(dest)
    work = ROOT/"dataset/workloads"/graph
    edges, workload = ROOT/"dataset/prepared"/f"{graph}.edges", work/"benchmark.tsv"
    manifest, split = workload_spec(work, workload.name)
    graph_hash, query_hash = digest(edges), digest(workload)
    if graph_hash != manifest["graph_sha256"] or query_hash != split["sha256"]:
        raise ValueError("graph or workload differs from frozen manifest")
    binary, build = executable(method)
    identity = dict(graph=graph, method=method, pair=pair, cpu=cpu, threads=1, memory_bytes=MEMORY_BYTES,
                    repeats=5, warmup=1, graph_sha256=graph_hash, query_sha256=query_hash,
                    driver_sha256=digest(Path(__file__)), binary_sha256=digest(binary), **build)
    if dest.exists():
        receipt = json.loads((dest/"receipt.json").read_text())
        if receipt["identity"] != identity or any(digest(dest/f) != h for f,h in receipt["files"].items()):
            raise ValueError(f"completed external measurement changed: {dest}")
        return receipt["metrics"]

    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as folder:
        scratch = Path(folder)
        stage = scratch/"measurement"
        stage.mkdir()
        requests = scratch/"requests.tsv"
        with workload.open() as source, requests.open("w") as out:
            rows = list(csv.DictReader(source, delimiter="\t"))
            for q in rows:
                out.write(f"{q['s']}\t{q['t']}\t{q['k']}\n")
        if len(rows) != split["queries"] or {int(q["k"]) for q in rows} != {2,4,6}:
            raise ValueError("incomplete mixed workload")
        args = [str(manifest["nodes"]), edges, requests]
        if method == "vcrea-plus":
            args = [method, *args, "1"]
        with (stage/"build.log").open("w") as log:
            result = subprocess.run(
                ["taskset", "-c", str(cpu), "prlimit", f"--as={MEMORY_BYTES}:{MEMORY_BYTES}", "--",
                 "/usr/bin/time", "-f", "%M", "-o", stage/"peak_kib.txt", binary, *args],
                env=dict(os.environ, KHOP_QUERY_REPEATS="5"), stderr=log, stdout=subprocess.PIPE,
                text=True, check=True)
        raw = json.loads(result.stdout)
        predictions = raw.pop("predictions")
        truth = "".join("1" if 0 <= int(q["d"]) <= int(q["k"]) else "0" for q in rows)
        if predictions != truth or raw["query_repeats"] != 5:
            raise ValueError(f"{graph}/{method}: answer stream or timing protocol differs")
        (stage/"answers.tsv").write_text("yes\n" + "\n".join(predictions) + "\n")
        metrics = dict(graph=graph, method=method, pair=pair, queries=len(rows), mismatches=0,
                       build_s=raw["build_ns"]/1e9, mean_us=raw["median_query_ns"]/len(rows)/1e3,
                       batch_ns=raw["median_query_ns"], first_batch_ns=raw["query_ns"],
                       index_bytes=raw["index_allocated_bytes"], ready_kib=raw["ready_rss_kib"],
                       peak_kib=int((stage/"peak_kib.txt").read_text()), build_peak_kib="NA",
                       query_peak_kib="NA", graph_sha256=graph_hash, query_sha256=query_hash,
                       answers_sha256=digest(stage/"answers.tsv"))
        with (stage/"metrics.tsv").open("w") as stream:
            writer = csv.DictWriter(stream, fieldnames=metrics, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerow(metrics)
        files = {p.name:digest(p) for p in stage.iterdir()}
        receipt = dict(identity=identity, metrics=metrics, files=files, raw=raw,
                       requests_sha256=digest(requests), thresholds=sorted({int(q["k"]) for q in rows}))
        (stage/"receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True)+"\n")
        stage.rename(dest)
    return metrics


def measure_external(out, method, pair, *, graph="wiki-Vote", cpu=46):
    return run(graph, method, cpu, Path(out)/graph/method/f"pair-{pair}", pair)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", default="wiki-Vote")
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--pair", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True, help="directory for this measurement")
    args = parser.parse_args()
    print(json.dumps(run(args.graph, args.method, args.cpu, args.output, args.pair), sort_keys=True))
