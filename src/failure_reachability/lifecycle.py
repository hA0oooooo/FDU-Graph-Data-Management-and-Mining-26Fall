"""Measure full rebuilds of the exact same graph while replaying unchanged requests."""
import argparse
import csv
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from statistics import median

from break_even import CHECKPOINTS, INDEXED, LIB, METHODS, ONLINE, capped, check_timings
from review_eval import ROOT, digest, records
from showcase_cross import write_requests
from showcase_faults import profile_counts, request_id

PARENT = Path("cache/failure-reachability/showcase/faults/paired")
GRAPHS = ("email-Eu-core", "web-Google")
ROUNDS = 5


def save(path, rows):
    with path.open("w", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=rows[0], delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def frozen_inputs(graph):
    meta = json.loads(Path(f"dataset/frozen/{graph}.json").read_text())
    edges = Path(f"dataset/prepared/{graph}.edges")
    directory = PARENT / graph / "group-1"
    sources = directory / "sources.txt"
    if digest(edges) != meta["edges_sha256"] or digest(sources) != json.loads(
            (directory/"receipt.json").read_text())["source_sha256"]:
        raise ValueError("graph or source fingerprint mismatch")
    streams = {}
    for profile in ("flip-50", "flip-50-clustered"):
        req = directory / (profile+"-requests.tsv")
        info = json.loads((directory/(profile+".json")).read_text())
        if info["status"] != "verified" or digest(req) != info["workload_sha256"]:
            raise ValueError("frozen matched workload has changed")
        streams[profile] = records(req)
    ordered, clustered = streams.values()
    if sorted(map(request_id, ordered)) != sorted(map(request_id, clustered)):
        raise ValueError("clustered control must preserve the query multiset")
    counts = Counter(int(r["source"]) for r in ordered)
    top = min(counts, key=lambda source: (-counts[source], source))
    single = [r for r in ordered if int(r["source"]) == top]
    return [str(meta["nodes"]), edges], sources, ordered, clustered, single


def replay(graph, cpu, work):
    graph_args, full, ordered, clustered, single = frozen_inputs(graph)
    output = work / graph
    output.mkdir()
    only = output / "one-source.txt"
    only.write_text(single[0]["source"]+"\n")
    scenarios = [
        ("mixed", ordered, full, (1,2,4,8)),
        ("clustered", clustered, full, (1,8)),
        ("single-provisioned", single, only, (1,)),
        ("single-overprovisioned", single, full, (1,))
    ]
    all_rounds, input_checks = [], []
    for name, sequence, selected, resets in scenarios:
        sources = selected.read_text().splitlines()
        for builds in resets:
            cells = defaultdict(list)
            for part in range(builds):
                segment = sequence[len(sequence)*part//builds:len(sequence)*(part+1)//builds]
                prefix = output/f"{name}-{builds}-{part}"
                input_file, timing = prefix.with_suffix(".requests.tsv"), prefix.with_suffix(".timing.tsv")
                write_requests(input_file, segment)
                capped(cpu, [PARENT/"break-even", *graph_args, selected, input_file, "-", timing,
                             str(ROUNDS), "all"], 300)
                checkpoints = [q for q in CHECKPOINTS if q < len(segment)] + [len(segment)]
                check_timings(timing, checkpoints, ROUNDS, METHODS, False)
                if timing.with_suffix(".tsv.failures").exists():
                    raise RuntimeError(f"failed benchmark method: {timing}")
                for r in records(timing):
                    if int(r["queries"]) == len(segment):
                        cells[r["method"],int(r["round"])].append(r)
                input_checks.append(dict(graph=graph, traffic=name, builds=builds, segment=part,
                    queries=len(segment), flips=profile_counts(segment)["flip"], active_sources=len({r["source"] for r in segment}),
                    keys=len({(r["source"],r["failed"]) for r in segment}), sources_sha256=digest(selected),
                    input_sha256=digest(input_file), timing_sha256=digest(timing)))
            for (method, round_id), paired in sorted(cells.items()):
                if len(paired) != builds:
                    raise RuntimeError("incomplete epoch sequence")
                build_ns = sum(int(r["build_ns"]) for r in paired)
                query_ns = sum(int(r["query_ns"]) for r in paired)
                all_rounds.append(dict(graph=graph,traffic=name,builds=builds,configured_sources=len(sources),
                    active_sources=len({r["source"] for r in sequence}), requests=len(sequence),
                    method=method,round=round_id,build_ns=build_ns,query_ns=query_ns,total_ns=build_ns+query_ns,
                    hits=sum(int(r["hits"]) for r in paired)))
            print(graph,name,builds,len(sequence),"verified",flush=True)
    return all_rounds,input_checks


def paired_summary(rounds):
    groups = defaultdict(lambda: defaultdict(dict))
    for r in rounds:
        key = tuple(r[k] for k in ("graph","traffic","builds","configured_sources","active_sources","requests"))
        groups[key][r["method"]][r["round"]] = r
    result = []
    for key, methods in groups.items():
        for family, choices in (("indexed",INDEXED[1:]),("online",ONLINE),("batch",ONLINE+("grouped",))):
            reference = min(choices,key=lambda m: median(r["total_ns"] for r in methods[m].values()))
            direct, ref = methods["direct-rank"], methods[reference]
            delta = [ref[i]["total_ns"]-direct[i]["total_ns"] for i in range(ROUNDS)]
            result.append(dict(zip(("graph","traffic","builds","configured_sources","active_sources","requests"),key),
                 family=family,baseline=reference,direct_ms=median(r["total_ns"] for r in direct.values())/1e6,
                 baseline_ms=median(r["total_ns"] for r in ref.values())/1e6,
                 paired_gain_ms=median(delta)/1e6,direct_wins=sum(d>0 for d in delta),rounds=ROUNDS))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpus", nargs=2, type=int, required=True)
    parser.add_argument("--work", type=Path, default=Path("cache/failure-reachability/inline/lifecycle"))
    parser.add_argument("--out", type=Path, default=Path("output/failure-reachability/inline"))
    args = parser.parse_args()
    protocol = json.loads((PARENT/"protocol.json").read_text())
    if digest(PARENT/"break-even") != protocol["binaries"]["break-even"] or digest(LIB)!=protocol["esti_sha256"]:
        raise ValueError("baseline binary fingerprint mismatch")
    if not set(args.cpus)<=os.sched_getaffinity(0) or len({Path(
            f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list").read_text() for c in args.cpus})!=2:
        parser.error("provide two distinct physical cores")
    (ROOT/args.work).mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(replay,g,c,ROOT/args.work) for g,c in zip(GRAPHS,args.cpus)]
        rounds, checks = [], []
        for job in jobs:
            data, proofs = job.result()
            rounds.extend(data)
            checks.extend(proofs)
    out = ROOT/args.out
    out.mkdir(parents=True,exist_ok=True)
    tables = {"lifecycle-rounds":rounds,"lifecycle":paired_summary(rounds),"lifecycle-inputs":checks}
    for name,data in tables.items():
        save(out/(name+".tsv"),data)
    manifest = dict(suite="nine exact methods; periodic full rebuild on the same canonical graph",rounds=ROUNDS,
        within_round="sum each contiguous segment's measured build and query times before paired comparison",
        pricing="graph load/verification and process startup excluded; index and online workspace reset every segment",
        input="matched group 1; same ordered sequence partitioned into epochs; clustered controls permute same requests",
        sources="single-source slice uses highest support, tie by lowest ID, same traffic served with 1 vs 16 configured sources",
        graph_sha256={g:json.loads(Path(f"dataset/frozen/{g}.json").read_text())["edges_sha256"] for g in GRAPHS},
        program_sha256=digest(Path(__file__)), binaries=protocol["binaries"], esti_sha256=protocol["esti_sha256"],
        tables_sha256={name+".tsv":digest(out/(name+".tsv")) for name in tables})
    (out/"lifecycle-verification.json").write_text(json.dumps(manifest,indent=2)+"\n")


if __name__=="__main__":
    main()
