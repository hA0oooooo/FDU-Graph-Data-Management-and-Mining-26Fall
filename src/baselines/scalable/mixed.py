"""Benchmark simultaneous Scalable K-Reach threshold indices on the frozen mixed stream."""
import argparse
import csv
import hashlib
import json
import os
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "src"))
from workload import workload_spec

OUT = ROOT / "output/baselines/scalable"
LARGE = ("soc-LiveJournal1", "soc-Pokec")
FIXED = "scalable-k-reach"
GENERAL = "gen-k-reach"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f, delimiter="\t"))


def executable():
    inputs = [HERE / "mixed.cpp", HERE / "scalable.cpp", ROOT / "src/benchmark_metrics.hpp"]
    flags = ["-O3", "-std=c++17"]
    build = dict(sources={str(p.relative_to(ROOT)): digest(p) for p in inputs}, flags=flags,
                 compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip())
    key = hashlib.sha256(json.dumps(build, sort_keys=True).encode()).hexdigest()
    directory = ROOT / "cache/scalable-mixed" / key
    directory.mkdir(parents=True, exist_ok=True)
    binary = directory / "mixed"
    if not binary.exists():
        with TemporaryDirectory(dir=directory) as tmp:
            staged = Path(tmp) / "mixed"
            subprocess.run(["g++", *flags, inputs[0], "-o", staged], check=True)
            staged.replace(binary)
    return binary, build


def measure(graph, method, cpu, binary, build):
    dest = OUT / "runs" / graph / method
    edges = ROOT / "dataset/prepared" / f"{graph}.edges"
    queries = ROOT / "dataset/workloads" / graph / "benchmark.tsv"
    spec, split = workload_spec(queries.parent, queries.name)
    gh, qh = digest(edges), digest(queries)
    if gh != spec["graph_sha256"] or qh != split["sha256"]:
        raise ValueError(f"frozen inputs changed: {graph}")
    identity = dict(graph=graph, method=method, graph_sha256=gh, query_sha256=qh,
                    driver_sha256=digest(Path(__file__)), binary_sha256=digest(binary), **build,
                    threads=1, memory_gib=48, warmup=1, repeats=5, b=1000, d2_cap=128)
    if dest.exists():
        receipt = json.loads((dest / "receipt.json").read_text())
        # A summary-only edit can change this driver. Preserve the producer's
        # fingerprint and compare every measurement input and executable.
        expected = dict(identity, driver_sha256=receipt["identity"]["driver_sha256"])
        if receipt["identity"] != expected or any(digest(dest/f) != h for f,h in receipt["files"].items()):
            raise ValueError(f"completed measurement changed: {dest}")
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=dest.parent) as tmp:
            stage = Path(tmp) / "run"
            stage.mkdir()
            answers = stage / "answers.txt"
            with (stage / "stderr.txt").open("w") as err:
                proc = subprocess.run(
                    ["taskset", "-c", str(cpu), "prlimit", f"--as={48 << 30}:{48 << 30}", "--",
                     "/usr/bin/time", "-f", "%M", "-o", stage / "peak_kib.txt", binary,
                     str(spec["nodes"]), edges, queries, "mixed" if method==FIXED else "general",
                     "1000", "128", answers], env=dict(os.environ, KHOP_QUERY_REPEATS="5"),
                    text=True, stdout=subprocess.PIPE, stderr=err)
            if proc.returncode:
                raise RuntimeError(f"{graph}/{method} exited {proc.returncode}: {(stage/'stderr.txt').read_text()[-500:]}")
            raw = json.loads(proc.stdout)
            (stage / "metrics.json").write_text(proc.stdout)
            request = rows(queries)
            expectation = [str(int(0 <= int(q["d"]) <= int(q["k"]))) for q in request]
            sizes = raw.get("threshold_bytes", [])
            if (len(request) != split["queries"] or raw["n_queries"] != len(request)
                    or {q["k"] for q in request}!={"2","4","6"} or raw["query_repeats"] != 5
                    or answers.read_text().splitlines() != expectation
                    or (method==FIXED and (len(sizes)!=3 or sum(sizes)!=raw["index_allocated_bytes"]))):
                raise ValueError(f"frozen answers, query count or allocation mismatch: {graph}/{method}")
            metrics=dict(graph=graph, method=method, pair=1, build_s=raw["build_s"],
                         index_bytes=raw["index_allocated_bytes"], mean_us=raw["median_queries_s"]*1e6/len(request),
                         queries=len(request), mismatches=0, timing="warmup_median", warmup=1, timed_batches=5,
                         ready_kib=raw["ready_rss_kib"], peak_kib=int((stage/"peak_kib.txt").read_text()),
                         threads=1, memory_gib=48, cpu=cpu, b=1000, d2_cap=128,
                         query_order="frozen_interleaved", first_batch_s=raw["queries_s"],
                         median_batch_s=raw["median_queries_s"],
                         k2_bytes=sizes[0] if sizes else "NA", k4_bytes=sizes[1] if sizes else "NA",
                         k6_bytes=sizes[2] if sizes else "NA", graph_sha256=gh, query_sha256=qh,
                         answers_sha256=digest(answers), binary_sha256=identity["binary_sha256"])
            receipt=dict(identity=identity, metrics=metrics, files={p.name:digest(p) for p in stage.iterdir()})
            (stage/"receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True)+"\n")
            stage.rename(dest)
    return dict(**receipt["metrics"], status="verified", receipt_sha256=digest(dest/"receipt.json"),
                raw_path=str(dest.relative_to(ROOT)))


def save(results):
    records=sorted(results,key=lambda r:(r["graph"],r["method"]))
    path=OUT/"mixed.tsv"
    staging=path.with_suffix(".part")
    with staging.open("w") as f:
        first=("graph","method","pair","status","build_s","index_bytes","mean_us","queries","mismatches")
        columns=[*first,*sorted(set(records[0])-set(first))]
        writer=csv.DictWriter(f,fieldnames=columns,delimiter="\t",lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    staging.replace(path)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cpus", type=int, nargs="+", default=[46], help="distinct single-core process slots")
    args=p.parse_args()
    if len(set(args.cpus))!=len(args.cpus): p.error("duplicate CPU")
    stats=sorted(rows(ROOT/"dataset/graph_stats.tsv"),key=lambda r:int(r["edges"]))
    small=[(r["graph"],FIXED) for r in stats if r["graph"] not in LARGE]
    # Leave one slot for the smaller datasets while the large constructions run.
    jobs=deque([small[0],(LARGE[0],GENERAL),(LARGE[0],FIXED),(LARGE[1],GENERAL),*small[1:],(LARGE[1],FIXED)])
    binary,build=executable()
    OUT.mkdir(parents=True,exist_ok=True)
    done=[]
    published=(OUT/"mixed.tsv").exists() and len(rows(OUT/"mixed.tsv"))==len(small)+4
    lock=Lock()
    def worker(cpu):
        while True:
            with lock:
                if not jobs: return
                graph,method=jobs.popleft()
            row=measure(graph,method,cpu,binary,build)
            with lock:
                done.append(row)
                if not published or len(done)==len(small)+4:
                    save(done)
                print(graph,method,row["build_s"],row["index_bytes"],row["mean_us"],flush=True)
    with ThreadPoolExecutor(max_workers=len(args.cpus)) as pool:
        list(pool.map(worker,args.cpus))

if __name__=="__main__":
    main()
