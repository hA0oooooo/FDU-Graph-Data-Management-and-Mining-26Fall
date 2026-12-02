"""Measure the published all-label ULKR specialization on frozen directed queries."""
import argparse
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from workload import workload_spec

OUT = ROOT / "output/baselines/ulkr"
BIN = ROOT / "cache/ulkr/run"
FIELDS = ("graph method status queries checked mismatches build_s index_bytes index_allocated_bytes "
          "upper_payload_bytes lower_payload_bytes mean_us bibfs_mean_us first_batch_s query_repeats "
          "warmup timed_batches threads solver_threads build_threads memory_gib "
          "ready_rss_kib peak_rss_kib lower_alloc_bound_bytes graph_sha256 query_sha256").split()

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()

def measured(graph, cpu, cap, threads, reuse_upper=False):
    work = ROOT / "dataset/workloads" / graph
    meta, spec = workload_spec(work, "benchmark.tsv")
    edges = ROOT / "dataset/prepared" / (graph + ".edges")
    query = work / "benchmark.tsv"
    if sha(edges) != meta["graph_sha256"] or sha(query) != spec["sha256"]:
        raise ValueError(f"{graph}: input digest differs")
    packed = threads > 1
    engine = BIN.parent / "packed" if packed else BIN
    staged = None
    if reuse_upper:
        engine = BIN.parent / "packed-staged"
        folder = BIN.parent / "upper"
        staged = json.loads((folder / (graph + ".json")).read_text())
        staged_file = folder / (graph + ".bin")
        if not packed or staged["graph_sha256"] != meta["graph_sha256"] or sha(staged_file) != staged["index_sha256"]:
            raise ValueError("incompatible staged upper under current graph and builder")
    binary_hash = sha(engine)
    cmd = [engine, str(meta["nodes"]), edges, query]
    if packed:
        cmd.extend([str(threads), str(cpu)])
    if staged:
        cmd.append(staged_file)
    def limit():
        resource.setrlimit(resource.RLIMIT_AS, (cap << 30, cap << 30))
        os.sched_setaffinity(0, range(cpu, cpu + threads))
    execution = subprocess.run(cmd, text=True,
                               stdout=subprocess.PIPE, check=True, preexec_fn=limit,
                               env={**os.environ, "KHOP_QUERY_REPEATS": "5",
                                    "OMP_PROC_BIND": "false", "OMP_NUM_THREADS": str(threads)})
    data = json.loads(execution.stdout)
    if staged:
        if data["upper_payload_bytes"] != staged["payload_bytes"]:
            raise ValueError("staged upper payload differs")
        data["upper_load_s"] = data.pop("upper_local_s")
        data["upper_build_s"] = staged["upper_build_s"]
        data["upper_write_s"] = staged["write_s"]
        # Include both the original upper build/write and the measured load/full lower build.
        data["build_s"] += staged["upper_build_s"] + staged["write_s"]
        data["staged_upper_sha256"] = staged["index_sha256"]
    elif "upper_local_s" in data:
        data["upper_build_s"] = data.pop("upper_local_s")
    expected = []
    with query.open() as f:
        for row in csv.DictReader(f, delimiter="\t"):
            d, k = int(row["d"]), int(row["k"])
            expected.append("1" if 0 <= d <= k else "0")
    if len(expected) != spec["queries"] or "".join(expected) != data["predictions"]:
        raise ValueError(f"{graph}: prediction mismatch")
    data.update(graph=graph, method="ulkr-single-label", status="verified", memory_gib=cap,
                threads=threads, solver_threads=1, build_threads=threads, warmup=1, timed_batches=5,
                graph_sha256=meta["graph_sha256"], query_sha256=spec["sha256"],
                cpu_affinity=cpu, builder="packed-lower" if packed else "scalar", binary_sha256=binary_hash)
    return data

def save(record):
    target = OUT / "runs" / (record["graph"] + ".json")
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(record) + "\n")
    temp.replace(target)

def summarize():
    with (OUT / "runs/summary.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        by_graph = {}
        capacity_file = ROOT / "output/baselines/ulkr/lower-capacity.tsv"
        if OUT == ROOT / "output/baselines/ulkr" and capacity_file.exists():
            with capacity_file.open() as f:
                for r in csv.DictReader(f, delimiter="\t"):
                    bound = max(int(r["lower_payload_bytes"]), int(r["vector_capacity_bytes"]))
                    if bound > 48 << 30:
                        by_graph[r["graph"]] = dict(
                            graph=r["graph"], method="ulkr-single-label", status="lower_index_exceeds_budget",
                            queries=r["queries"], checked=0, memory_gib=48, lower_alloc_bound_bytes=bound,
                            graph_sha256=r["graph_sha256"], query_sha256=r["query_sha256"])
        for path in (OUT / "runs").glob("*.json"):
            r = json.loads(path.read_text())
            by_graph[r["graph"]] = r
        coverage = ROOT / "output/baselines/coverage.tsv"
        with coverage.open() as stream:
            prior = {r["graph"]: r for r in csv.DictReader(stream,delimiter="\t")
                     if r["method"] == "pll" and r["status"] == "verified"}
        for g, row in by_graph.items():
            if row["status"] != "verified" or g not in prior:
                continue
            pll = prior[g]
            if ((row["graph_sha256"], row["query_sha256"]) != (pll["graph_sha256"], pll["query_sha256"]) or
                    row["lower_payload_bytes"] != int(pll["index_payload_bytes"])):
                raise ValueError(f"{g}: unverified single-label reduction")
        dest = OUT / "main.tsv"
        if dest.exists():
            with dest.open() as f:
                published = {r["graph"] for r in csv.DictReader(f, delimiter="\t") if r["status"] == "verified"}
            local = {r["graph"] for r in by_graph.values() if r["status"] == "verified"}
            if published - local:
                dest = OUT / "runs/partial.tsv"
        if not by_graph:
            return
        temp = dest.with_suffix(".tmp")
        with temp.open("w") as f:
            w = csv.DictWriter(f, FIELDS, dialect="excel-tab", extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            w.writerows(by_graph[g] for g in sorted(by_graph))
        temp.replace(dest)

def summarize_pressure():
    top = ROOT / "output/baselines/ulkr"
    dest = top / "pressure.tsv"
    columns = FIELDS + ["builder", "upper_build_s", "upper_write_s", "upper_load_s", "lower_and_finalize_s"]
    with (top / "runs/summary.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        recs = []
        for p in sorted((top / "pressure").glob("memory-*GiB/runs/*.json")):
            row = json.loads(p.read_text())
            if "upper_build_s" in row:
                row["lower_and_finalize_s"] = row["build_s"] - row["upper_build_s"] - row.get("upper_load_s", 0) - row.get("upper_write_s", 0)
            recs.append(row)
        if not recs:
            return
        if dest.exists():
            with dest.open() as f:
                published = {(r["graph"], r["memory_gib"]) for r in csv.DictReader(f, delimiter="\t")}
            current = {(r["graph"], str(r["memory_gib"])) for r in recs}
            if published - current:
                dest = top / "runs/pressure-partial.tsv"
        temp = dest.with_suffix(".tmp")
        with temp.open("w") as f:
            w = csv.DictWriter(f, columns, dialect="excel-tab", extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            w.writerows(recs)
        temp.replace(dest)

def write_capacity_evidence():
    dest = ROOT / "output/baselines/ulkr/lower-capacity.tsv"
    fields = ("graph method labels lower_payload_bytes vector_capacity_bytes queries graph_sha256 query_sha256 "
              "source_receipt_sha256").split()
    with dest.with_suffix(".tmp").open("w") as stream:
        writer = csv.DictWriter(stream, fields, dialect="excel-tab", lineterminator="\n")
        writer.writeheader()
        for graph in ("soc-LiveJournal1", "soc-Pokec"):
            group = ROOT / "output/baselines/pressure/methods/pll" / graph
            receipt = group / "memory-256GiB/raw" / graph / "pll.json"
            proof = json.loads(receipt.read_text())
            r = proof["results"][0]
            meta, spec = workload_spec(ROOT / "dataset/workloads" / graph, "benchmark.tsv")
            if proof["edges_sha256"] != meta["graph_sha256"] or proof["queries_sha256"] != spec["sha256"]:
                raise ValueError("capacity evidence graph/workload differs")
            writer.writerow(dict(graph=graph, method=proof["results"][0]["method"], labels=r["labels"],
                                 lower_payload_bytes=r["encoded_bytes"], vector_capacity_bytes=r["vector_capacity_bytes"],
                                 queries=spec["queries"], graph_sha256=meta["graph_sha256"],
                                 query_sha256=spec["sha256"], source_receipt_sha256=sha(receipt)))
    dest.with_suffix(".tmp").replace(dest)

def build(threads, reuse_upper=False):
    BIN.parent.mkdir(parents=True, exist_ok=True)
    targets = [("check.cpp", "check")]
    if threads == 1:
        targets.append(("ulkr.cpp", "run"))
    for source, target in targets:
        subprocess.run(["c++", "-O3", "-std=c++17", "-march=native",
                        ROOT / "src/baselines/ulkr" / source, "-o", BIN.parent / target], check=True)
    subprocess.run([BIN.parent / "check"], check=True)
    if threads > 1:
        for name in ("check_packed", "packed"):
            subprocess.run(["c++", "-O3", "-std=c++17", "-march=native", "-fopenmp",
                            ROOT / f"src/baselines/ulkr/{name}.cpp", "-o",
                            BIN.parent / ("packed-staged" if reuse_upper and name == "packed" else name)], check=True)
        subprocess.run([BIN.parent / "check_packed"],check=True)

if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("graphs", nargs="*")
    p.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    p.add_argument("--memory-gib", type=int, default=48)
    p.add_argument("--reuse-upper", action="store_true", help="load the verified staged upper index and include its build and I/O costs")
    p.add_argument("--build-threads", type=int, default=1)
    p.add_argument("--build", action="store_true", help="compile and check all directed four-vertex graphs")
    p.add_argument("--extract-capacity", action="store_true", help="verify and compact the two historical PLL receipts")
    args=p.parse_args()
    if args.memory_gib != 48:
        OUT = OUT / "pressure" / f"memory-{args.memory_gib}GiB"
    if args.build:
        build(args.build_threads, args.reuse_upper)
    if args.extract_capacity:
        write_capacity_evidence()
    if args.build and not args.graphs and not args.extract_capacity:
        sys.exit(0)
    (OUT / "runs").mkdir(parents=True,exist_ok=True)
    for g in args.graphs:
        save(measured(g, args.cpu, args.memory_gib, args.build_threads, args.reuse_upper))
        summarize()
        summarize_pressure()
        print(g, flush=True)
    summarize()
    summarize_pressure()
