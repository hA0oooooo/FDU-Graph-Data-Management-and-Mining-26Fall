"""Directed unit-weight WKRI on the frozen mixed workload, with a same-core BiBFS anchor."""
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
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "src"))
from workload import workload_spec

METHODS = ("lwkri", "gwkri", "bibfs")
OUT = ROOT / "output/baselines/wkri"
FIELDS = ("graph method status queries mismatches build_s index_bytes mean_us ready_kib peak_kib "
          "batch_ns first_batch_ns repeats cpu threads memory_gib graph_sha256 query_sha256 answers_sha256 "
          "hubs entries").split()
FLAGS = ["-O3", "-std=c++17"]


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def binary(method):
    if method == "bibfs":
        inputs = [ROOT/"src/radius/search.cpp", ROOT/"src/radius/graph.hpp"]
    else:
        inputs = [HERE/"unit.cpp", HERE.parent/"cover/labels.cpp", HERE.parent/"cover/label_row.hpp"]
    inputs.append(ROOT/"src/benchmark_metrics.hpp")
    build = dict(compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip(),
                 flags=FLAGS, sources={str(p.relative_to(ROOT)):digest(p) for p in inputs})
    key = hashlib.sha256(json.dumps(build, sort_keys=True).encode()).hexdigest()
    cache = ROOT / "cache/wkri" / key
    cache.mkdir(parents=True, exist_ok=True)
    exe = cache / "run"
    if not exe.exists():
        with TemporaryDirectory(dir=cache) as tmp:
            compiled = Path(tmp)/"run"
            subprocess.run(["g++", *FLAGS, inputs[0], "-o", compiled], check=True)
            compiled.replace(exe)
    return exe, build


def run(graph, method, cpu, memory):
    edges = ROOT/"dataset/prepared"/f"{graph}.edges"
    work = ROOT/"dataset/workloads"/graph
    workload = work/"benchmark.tsv"
    manifest, split = workload_spec(work, workload.name)
    gh, qh = digest(edges), digest(workload)
    if gh != manifest["graph_sha256"] or qh != split["sha256"]:
        raise ValueError(f"{graph}: graph or workload differs from manifest")
    exe, build = binary(method)
    identity = dict(graph_sha256=gh, query_sha256=qh, method=method, cpu=cpu, threads=1,
                    memory_gib=memory, warmup=1, repeats=5, binary_sha256=digest(exe),
                    driver_sha256=digest(Path(__file__)), **build)
    dest = OUT/method/graph
    if dest.exists():
        prior = json.loads((dest/"receipt.json").read_text())
        # A source-only relocation of an unchanged label type produced byte-identical binaries.
        # Reuse an intact measurement only when all execution inputs and the executable match.
        keys = identity.keys() - {"sources", "driver_sha256"}
        if (any(prior["identity"].get(k) != identity[k] for k in keys)
                or any(digest(dest/p) != h for p,h in prior["files"].items())):
            raise ValueError(f"{dest}: existing measurement differs")
        return prior["metrics"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    with workload.open() as f:
        truth = [int(0 <= int(q["d"]) <= int(q["k"])) for q in csv.DictReader(f, delimiter="\t")]
    if len(truth) != split["queries"]:
        raise ValueError("incomplete frozen queries")
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)/"result"
        stage.mkdir()
        args = [str(manifest["nodes"]), edges, workload]
        if method == "bibfs":
            args += [stage, "bibfs"]
        else:
            args = [method, *args]
        cap = memory * 1024**3
        with (stage/"build.log").open("w") as log:
            res = subprocess.run(["taskset", "-c", str(cpu), "prlimit", f"--as={cap}:{cap}", "--",
                                  "/usr/bin/time", "-f", "%M", "-o", stage/"peak_kib.txt", exe, *args],
                                 stdout=subprocess.PIPE, stderr=log, text=True,
                                 env=dict(os.environ, KHOP_QUERY_REPEATS="5"))
        m = dict(graph=graph, method=method, cpu=cpu, threads=1, memory_gib=memory,
                 graph_sha256=gh, query_sha256=qh)
        if res.returncode:
            if "bad_alloc" not in (stage/"build.log").read_text():
                raise RuntimeError(f"{method}/{graph} exit {res.returncode}: "+(stage/"build.log").read_text()[-800:])
            m.update(status="memory_limit", peak_kib=int((stage/"peak_kib.txt").read_text().splitlines()[-1]))
        else:
            if method == "bibfs":
                raw = next(csv.DictReader(res.stdout.splitlines(), delimiter="\t"))
                with (stage/"bibfs.tsv").open() as f:
                    answers = [int(r["answer"]) for r in csv.DictReader(f, delimiter="\t")]
                (stage/"bibfs.tsv").unlink()
                m.update(build_s=0, index_bytes=0, ready_kib=int(raw["ready_rss_kib"]),
                         batch_ns=round(float(raw["median_batch_ms"])*1e6),
                         first_batch_ns=round(float(raw["batch_ms"])*1e6), repeats=int(raw["query_repeats"]))
            else:
                raw = json.loads(res.stdout)
                answers = list(map(int, raw.pop("answers")))
                m.update(raw)
            if answers != truth or m["repeats"] != 5:
                raise ValueError(f"{method}/{graph}: wrong answers or timing protocol")
            answers_file = stage/"answers.tsv"
            answers_file.write_text("answer\n" + "".join(f"{a}\n" for a in answers))
            m.update(queries=len(answers), mismatches=0, status="verified",
                     mean_us=m["batch_ns"]/len(answers)/1000, answers_sha256=digest(answers_file),
                     peak_kib=int((stage/"peak_kib.txt").read_text()))
        receipt = dict(identity=identity, metrics=m, files={p.name:digest(p) for p in stage.iterdir()})
        (stage/"receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True)+"\n")
        stage.rename(dest)
    return m



if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--graphs", nargs="+")
    cli.add_argument("--methods", nargs="+", choices=METHODS, default=METHODS)
    cli.add_argument("--cpu", type=int)
    cli.add_argument("--memory-gib", type=int, default=48)
    cli.add_argument("--summarize", action="store_true")
    a = cli.parse_args()
    if a.graphs:
        if a.cpu is None:
            cli.error("specify a CPU core")
        for graph in a.graphs:
            for method in a.methods:
                result = run(graph, method, a.cpu, a.memory_gib)
                print(graph, method, result["status"], flush=True)
    if a.summarize:
        from table import summarize
        summarize()
