"""Refine the measured crossover of effective-fault queries on frozen source cohorts."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path

from break_even import CHECKPOINTS, LIB, METHODS, capped, check_timings, measure_input, summarize
from review_eval import ROOT, digest, records
from showcase_cross import write_requests as write_rows
from showcase_faults import BASE, GRAPHS, PROFILES, profile_counts

PRIOR = BASE / "paired"
GRAPH = "web-Google"
CUTS = (2000, 3500, 10000)
SEEDS = (80491, 80492)


def demand(row):
    return tuple(row[k] for k in ("source", "target", "k"))


def fresh_stream(old, new, seed, cpu, graph_args):
    capped(cpu, [PRIOR/"generate", *graph_args, old/"sources.txt", str(seed), "60000", new], 300)
    excluded = {demand(row) for filename in ("flip-50-requests.tsv", "warm-requests.tsv")
                for row in records(old/filename)}
    rows = records(new/"flip-50-requests.tsv")
    selected = []
    for i in range(0, len(rows), 4):
        block = rows[i:i+4]
        if not any(demand(r) in excluded for r in block):
            if len(block) != 4 or profile_counts(block)["flip"] != 2:
                raise ValueError("incomplete matched exchange block")
            selected.extend(block)
        if len(selected) == CUTS[-1]+128:
            break
    if len(selected) != CUTS[-1]+128 or len({demand(r) for r in selected}) != len(selected):
        raise ValueError("insufficient distinct held-out target-threshold tuples")
    warm = new/"warm-independent.tsv"
    write_rows(warm, selected[:128])
    return selected[128:], warm


def validate_parent(path):
    info = json.loads(path.with_suffix(".json").read_text())
    workload = path.with_name(path.stem+"-requests.tsv")
    if info["status"] != "verified" or digest(workload) != info["workload_sha256"]:
        raise ValueError(f"changed parent inputs: {path}")
    check_timings(path, info["checkpoints"], 5, METHODS, True)


def run_group(group, cpu, graph_args, out):
    old = PRIOR/GRAPH/f"group-{group}"
    source = old/"sources.txt"
    info = json.loads((old/"receipt.json").read_text())
    if digest(source) != info["source_sha256"]:
        raise ValueError("source fingerprint mismatch")
    new = out/"generated"/f"group-{group}"
    new.mkdir(parents=True)
    fresh, warm = fresh_stream(old, new, SEEDS[group-1], cpu, graph_args)
    paths, inputs = [], []
    for stream, rows, preload in (
        ("replay", records(old/"flip-50-requests.tsv"), old/"warm-requests.tsv"),
        ("disjoint", fresh, warm),
    ):
        target = out/stream/GRAPH/f"group-{group}"
        target.mkdir(parents=True)
        combined = []
        for q in CUTS:
            raw, traffic = target/f"timing-{q}.tsv", target/f"requests-{q}.tsv"
            write_rows(traffic, rows[:q])
            evidence = measure_input(traffic, GRAPH, group, "flip-50")
            full = evidence[-1]
            if full["queries"] != q or full["distinct"] != q or full["flip"]*2 != q:
                raise ValueError("invalid matched prefix")
            capped(cpu, [PRIOR/"break-even", *graph_args, source, traffic, preload,
                         raw, "5", "all"], 360)
            check_timings(raw, [r["queries"] for r in evidence], 5, METHODS, True)
            if raw.with_suffix(".tsv.failures").exists():
                raise ValueError("failed method")
            # Full-stream run supplies the original checkpoints. Short runs supply
            # only their predeclared endpoints; every row compares matched methods.
            combined.extend(r for r in records(raw)
                            if r["phase"]=="cold" and (q==CUTS[-1] or int(r["queries"])==q))
            inputs.append(dict(graph=GRAPH, group=group, stream=stream, queries=q, flips=full["flip"],
                generator_seed=SEEDS[group-1] if stream=="disjoint" else info["seed"],
                sources_sha256=digest(source), warm_sha256=digest(preload),
                requests_sha256=full["requests_sha256"], answers_sha256=full["answers_sha256"],
                timing_sha256=digest(raw)))
        path = target/"flip-50.tsv"
        write_rows(path, combined)
        check_timings(path, sorted(set(CUTS) | {q for q in CHECKPOINTS if q<=CUTS[-1]}),
                      5, METHODS, False)
        paths.append((stream, path))
    return paths, inputs


def analyze(grouped, out, public):
    curves, intervals = [], []
    for stream, paths in grouped.items():
        stats = out/"summary"/stream
        stats.mkdir(parents=True)
        summarize(paths, stats)
        if stream == "original":
            for name in ("envelope.tsv", "envelope-crossover.tsv"):
                if records(stats/name) != records(PRIOR/name):
                    raise ValueError(f"historical paired reconstruction mismatch: {name}")
        for table, result in (("envelope.tsv", curves), ("envelope-crossover.tsv", intervals)):
            result.extend(dict(stream=stream, **r) for r in records(stats/table))
    public.mkdir(parents=True, exist_ok=True)
    write_rows(public/"crossover-curves.tsv", curves)
    write_rows(public/"crossover.tsv", intervals)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpus", type=int, nargs=2, required=True)
    parser.add_argument("--cache", type=Path, default=Path("cache/failure-reachability/refinement/crossover"))
    parser.add_argument("--output", type=Path, default=Path("output/failure-reachability/refinement"))
    args=parser.parse_args()
    if not set(args.cpus)<=os.sched_getaffinity(0) or len({
        Path(f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list").read_text()
        for c in args.cpus}) != 2:
        parser.error("provide two available CPUs on distinct physical cores")
    out, public = ROOT/args.cache, ROOT/args.output
    out.mkdir(parents=True)
    base=json.loads((PRIOR/"protocol.json").read_text())
    for name in ("generate","break-even"):
        if digest(PRIOR/name)!=base["binaries"][name]:
            raise ValueError("benchmark binary fingerprint mismatch")
    if digest(LIB)!=base["esti_sha256"]:
        raise ValueError("ESTI fingerprint mismatch")
    meta=json.loads(Path(f"dataset/frozen/{GRAPH}.json").read_text())
    graph_args=[str(meta["nodes"]),Path(f"dataset/prepared/{GRAPH}.edges")]
    if digest(graph_args[1])!=meta["edges_sha256"]:
        raise ValueError("graph fingerprint mismatch")
    old=[PRIOR/g/f"group-{i}"/f"{p}.tsv" for g in GRAPHS for i in (1,2) for p in PROFILES]
    for p in old:
        validate_parent(p)
    grouped={"original":old,"replay":[],"disjoint":[]}
    inputs=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks=[pool.submit(run_group,i,c,graph_args,out) for i,c in enumerate(args.cpus,1)]
        for future in tasks:
            paths, trace=future.result()
            inputs.extend(trace)
            for stream,path in paths:
                grouped[stream].append(path)
    analyze(grouped,out,public)
    write_rows(public/"crossover-inputs.tsv",inputs)
    evidence=dict(graph_sha256=meta["edges_sha256"], protocol_sha256=digest(PRIOR/"protocol.json"),
                  source_sha256=digest(Path(__file__)), binaries=base["binaries"], esti_sha256=digest(LIB),
                  parent_timings={str(p.relative_to(PRIOR)):digest(p) for p in old},
                  cuts=CUTS, held_out_seeds=SEEDS, rounds=5, cpus=args.cpus,
                  held_out="same 16 sources; (source,target,k) disjoint from original mixed and warm streams",
                  counts="All nine methods share five rounds per checkpoint. Individual prefix runs at 2000 and 3500; 100,1000,5000,10000 from a continuous 10000-request run.",
                  units="Cold build plus prefix query time in ns; family winner is lowest median total over five runs at that prefix; stable lead requires paired median delta < 0 and >=4/5 round wins at consecutive checkpoints.",
                  tables={p.name:digest(p) for p in sorted(public.glob("crossover*.tsv"))})
    (public/"crossover-manifest.json").write_text(json.dumps(evidence,indent=2)+"\n")


if __name__=="__main__":
    main()
