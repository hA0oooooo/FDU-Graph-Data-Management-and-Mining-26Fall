"""Measure a paired graph and fault workload on one physical core."""

import argparse
import csv
import json
import os
from pathlib import Path
import random
import resource
from statistics import median
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from benchmark.common import ROOT, digest, inputs, read_rows

CACHE = ROOT / "cache/failure-reachability"
OUTPUT = ROOT / "output/failure-reachability"
GRAPHS = ("email-Eu-core", "web-Google", "cit-Patents", "web-BerkStan",
          "wiki-Talk", "soc-Pokec", "soc-LiveJournal1")
PROFILES = ("uniform", "witness-path", "independent-path")
METHODS = ("direct-rank", "ssrp-separator", "dso-near-tail", "esti-filter",
           "double-witness", "cached-bfs")
BATCHES, BATCH_SIZE, REPEATS = 12, 86, 5
REQUESTS = BATCHES * BATCH_SIZE
COLD = ("repeat", "batches", "build_ns", "query_ns", "index_bytes", "workspace_bytes", "peak_kib", "verified")
HOT = ("repeat", "k", "query_ns", "verified", "p50_batch_ns", "p95_batch_ns", "index_bytes", "workspace_bytes", "peak_kib")


def load_numeric(path, keys):
    if not path.is_file():
        return []
    return [dict(zip(keys, map(int, line.split()), strict=True))
            for line in path.read_text().splitlines()]


def publish(target, rows):
    if not rows:
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, prefix="."+target.name+"-",
                                     delete=False) as handle:
        temporary = Path(handle.name)
        try:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
            handle.flush()
            temporary.chmod(0o644)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def total(row):
    return row["build_ns"] + row["query_ns"]


def summarize(directory, dest, profile):
    workload, = read_rows(directory/"workload.tsv")
    failures = read_rows(directory/"failures.tsv")
    for phase in ("cold", "warm"):
        for kind in ("requests", "answers"):
            workload[f"{phase}_{kind}_sha256"] = digest(directory/f"{phase}.{kind}")

    accepted, coverage = {}, []
    for method in METHODS:
        cold = [r for r in load_numeric(directory/f"{method}.cold", COLD) if r["batches"] == BATCHES]
        hot = load_numeric(directory/f"{method}.hot", HOT)
        measured = [{r["repeat"] for r in phase if r["verified"] == REQUESTS} for phase in (cold, hot)]
        method_failure = next((r["status"] for r in failures if r["method"] == method), None)
        complete = all(len(rows) == REPEATS and len(ids) == REPEATS
                       for rows, ids in zip((cold, hot), measured, strict=True))
        status = method_failure or ("verified" if complete else "incomplete")
        coverage.append(dict(profile=profile, method=method, status=status, cold_repeats=len(measured[0]),
                             hot_repeats=len(measured[1]), queries=REQUESTS))
        if status == "verified":
            accepted[method] = cold, hot

    dest.mkdir(parents=True, exist_ok=True)
    publish(dest/"coverage.tsv", coverage)
    publish(dest/"failures.tsv", [dict(profile=profile, **r) for r in failures])
    publish(dest/"workloads.tsv", [dict(profile=profile, **workload)])
    if len(accepted) != len(METHODS):
        return

    for phase, filename in enumerate(("cold-repeats.tsv", "hot-repeats.tsv")):
        publish(dest / filename, [dict(profile=profile, method=m, **r)
                                  for m in METHODS for r in accepted[m][phase]])


def paired_summaries(directory, profile):
    phases = []
    for filename, fields in (("cold-repeats.tsv", COLD), ("hot-repeats.tsv", HOT)):
        measured = {m: [] for m in METHODS}
        for row in read_rows(directory / filename):
            if (row["profile"] != profile or int(row["verified"]) != REQUESTS
                    or ("batches" in row and int(row["batches"]) != BATCHES)
                    or ("k" in row and int(row["k"]) != 0)):
                raise ValueError(f"{directory}: invalid {filename} verification")
            measured[row["method"]].append({field: int(row[field]) for field in fields})
        for values in measured.values():
            values.sort(key=lambda r: r["repeat"])
            if [r["repeat"] for r in values] != list(range(REPEATS)):
                raise ValueError(f"{directory}: incomplete or duplicated paired rounds in {filename}")
        phases.append(measured)
    accepted = {m: (phases[0][m], phases[1][m]) for m in METHODS}
    baseline = min((m for m in METHODS if m != "direct-rank"),
                   key=lambda m: median(total(r) for r in accepted[m][0]))
    ref = {r["repeat"]: total(r) for r in accepted[baseline][0]}
    cold_summary, hot_summary = [], []
    for method, (cold, hot) in accepted.items():
        reduction = [1 - total(r)/ref[r["repeat"]] for r in cold]
        cold_summary.append(dict(profile=profile, batches=BATCHES, method=method, best_baseline=baseline,
            build_ms=round(median(r["build_ns"] for r in cold)/1e6, 5),
            total_ms=round(median(total(r) for r in cold)/1e6, 5),
            query_ms=round(median(r["query_ns"] for r in cold)/1e6, 5),
            resident_index_bytes=max(r["index_bytes"] for r in cold),
            workspace_bytes=max(r["workspace_bytes"] for r in cold),
            peak_kib=max(r["peak_kib"] for r in cold),
            paired_reduction_pct=round(100*median(reduction), 2),
            paired_ratios=",".join(f"{1-x:.7f}" for x in reduction),
            faster_trials=sum(x > 0 for x in reduction)))
        hot_summary.append(dict(profile=profile, k=0, method=method, queries=REQUESTS,
            index_bytes=max(r["index_bytes"] for r in hot),
            workspace_bytes=max(r["workspace_bytes"] for r in hot),
            query_ns=round(median(r["query_ns"]/REQUESTS for r in hot), 5),
            p50_batch_us=round(median(r["p50_batch_ns"] for r in hot)/1000, 4),
            p95_batch_us=round(median(r["p95_batch_ns"] for r in hot)/1000, 4),
            peak_kib=max(r["peak_kib"] for r in hot)))

    points = [(r["index_bytes"], r["query_ns"]) for r in hot_summary]
    for r, (space, latency) in zip(hot_summary, points, strict=True):
        r["pareto"] = not any(a <= space and b <= latency and (a < space or b < latency) for a, b in points)
    return cold_summary, hot_summary


COMPILER = ("g++", "-O3", "-std=c++20", "-Wall", "-Wextra", "-Werror")
ESTI_REVISION = "d893a28de9bf8f407ed24ebefc973f973be1e923"


def run_identity(library):
    files = [HERE/name for name in ("lifetime.cpp", "lifetime.py", "compact_eval.py",
                                     "rank.hpp", "compact.hpp", "algorithm.hpp", "forward_truth.hpp")]
    files.extend((HERE.parent/"benchmark"/name) for name in ("graph.hpp", "common.py"))
    files.append(HERE.parent/"baselines/failure/replacement.hpp")
    files.extend((HERE.parent/"baselines/esti").glob("fault_filter.*"))
    return dict(
        compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip(),
        compiler_flags=list(COMPILER[1:]),
        code={str(p.relative_to(ROOT)): digest(p) for p in sorted(files)},
        esti_filter=dict(library_sha256=digest(library), source_revision=ESTI_REVISION),
    )


def input_identity(uniform, spec, sha):
    eligible = sorted({int(r["s"]) for r in read_rows(uniform)})
    return dict(graph_sha256=spec["edges_sha256"], workload_sha256=sha,
                roots=random.Random(317).sample(eligible, BATCHES), source_seed=317,
                warmup_seed_offset=15000, warmup_batches=BATCHES)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", required=True, type=int)
    parser.add_argument("--graph", required=True, choices=GRAPHS)
    parser.add_argument("--profile", required=True, choices=PROFILES)
    parser.add_argument("--esti", required=True, type=Path)
    parser.add_argument("--memory-gib", type=int, choices=(48, 96), default=48)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    os.sched_setaffinity(0, {args.cpu})
    CACHE.mkdir(parents=True, exist_ok=True)
    uniform, edges, spec, sha = inputs(args.graph)
    data = input_identity(uniform, spec, sha)
    limit = args.memory_gib * 1024**3
    library = args.esti.resolve()
    identity = run_identity(library)

    def cap():
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        resource.setrlimit(resource.RLIMIT_STACK, (256<<20, 256<<20))

    with tempfile.TemporaryDirectory(dir=CACHE) as workspace:
        stage = Path(workspace)
        binary, roots = stage/"lifetime", stage/"roots"
        roots.write_text("".join(f"{s}\n" for s in data["roots"]))
        subprocess.run([*COMPILER, HERE/"lifetime.cpp", "-o", binary, library,
                        "-Wl,-rpath,"+str(library.parent)], check=True)
        subprocess.run([binary, str(spec["nodes"]), edges, roots, stage, args.profile, str(BATCHES),
                        str(REPEATS), str(BATCH_SIZE)],
                       check=True, preexec_fn=cap, env={**os.environ, "OMP_NUM_THREADS": "1"})
        dest = args.output/args.graph/"lifetime"
        summarize(stage/args.profile, dest, args.profile)
        receipt = dict(graph=args.graph, **data, **identity,
            edge_id_order="source-major CSR over normalized directed arcs",
            profiles=[args.profile], batches=BATCHES, batch_size=BATCH_SIZE,
            balanced_sources=True, repeats=REPEATS, memory_cap_bytes=limit, threads=1,
            replacement_methods=list(METHODS), binary_sha256=digest(binary),
            base_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, cwd=ROOT).strip())
        (dest/"protocol.json").write_text(json.dumps(receipt, indent=2)+"\n")


if __name__ == "__main__":
    main()
