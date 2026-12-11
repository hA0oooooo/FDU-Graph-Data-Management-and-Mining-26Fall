"""Compare fixed-key effective fault workloads with independently labeled edge deletions."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil

from break_even import HERE, INDEXED, LIB, METHODS, capped, cell, summarize
from review_eval import FLAGS, MEMORY, ROOT, digest, freeze, output, records, run, write_rows

GRAPHS = ("email-Eu-core", "web-Google")
PROFILES = ("flip-0", "flip-50", "flip-50-clustered")
BASE = Path("cache/failure-reachability/showcase/faults")


def compile_tools(directory):
    bench, generator = directory/"break-even", directory/"generate"
    run(["g++", *FLAGS, HERE/"break_even.cpp", LIB, "-o", bench])
    run(["g++", *FLAGS, HERE/"showcase_faults.cpp", "-o", generator])
    sources = [HERE/f for f in ("showcase_faults.cpp", "showcase_faults.py", "break_even.cpp",
                                "break_even.py", "review_eval.py", "online_fault_cache.hpp", "rank.hpp", "compact.hpp",
                                "algorithm.hpp")]
    sources += [Path(f) for f in ("src/benchmark/graph.hpp",
                                 "src/baselines/failure/replacement.hpp",
                                 "src/baselines/failure/subtree.hpp")]
    for source in sources:
        target = directory/"source"/source
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/source, target)
    return bench, generator, dict(
        git_head=output(["git", "rev-parse", "HEAD"]),
        compiler=output(["g++", "--version"]).splitlines()[0],
        flags=FLAGS, binaries={p.name: digest(p) for p in (bench,generator)},
        source_sha256={str(p): digest(ROOT/p) for p in sources},
        esti_sha256=digest(ROOT/LIB), edge_oracle="bounded forward BFS excluding canonical CSR edge",
        selection="one candidate per reachable source,target,k, exchanged between distinct "
                  "same-source same-original-distance same-k same-nominal-witness-position edges",
        interleaved_control="exact same ordered source and failed-edge keys at every row; exact "
                            "same source,target,k multiset and matched depth and slack at each row",
        grouped_control="same flip-50 request multiset reordered by fault key",
        nominal_position="position on original shortest-tree witness to the flip target only; "
                         "it is an off-witness failure for the exchanged control target",
        memory_limit_bytes=MEMORY, threads_per_process=1,
    )


def request_id(row):
    return tuple(int(row[c]) for c in ("source", "target", "k", "failed"))


def source_key(row):
    return int(row["source"]), int(row["failed"])


def profile_counts(rows):
    stats = Counter()
    for row in rows:
        d = int(row["original"])
        k = int(row["k"])
        after = int(row["deleted"])
        label = "original_no" if d>k else "unchanged" if d==after else "stretch" if after<=k else "flip"
        stats[label] += 1
    return dict(**{name: stats[name] for name in ("original_no", "unchanged", "stretch", "flip")},
                queries=len(rows), distinct=len({request_id(r) for r in rows}),
                fault_keys=len({source_key(r) for r in rows}))


def verify_matching(directory):
    data = {name: records(directory/f"{name}-requests.tsv") for name in PROFILES}
    zero, mixed, clustered = (data[name] for name in PROFILES)
    if not zero or len(zero)!=len(mixed) or len(zero)%4:
        raise ValueError("unequal, empty, or incomplete reciprocal blocks")
    if Counter(request_id(r)[:3] for r in zero)!=Counter(request_id(r)[:3] for r in mixed):
        raise ValueError("treatment changed source-target-threshold demand")
    if [source_key(r) for r in zero]!=[source_key(r) for r in mixed]:
        raise ValueError("treatment changed the available cache keys or their order")
    if any((r["original"],r["k"])!=(v["original"],v["k"]) for r,v in zip(zero,mixed)):
        raise ValueError("treatment changed the original distance or threshold")
    if sorted(request_id(r) for r in mixed)!=sorted(request_id(r) for r in clustered):
        raise ValueError("grouping changed the timed request multiset")

    warm = records(directory/"warm-requests.tsv")
    warm_tuples = {request_id(r)[:3] for r in warm}
    if any(request_id(r)[:3] in warm_tuples for r in zero):
        raise ValueError("warm-up demand overlaps the timed tuples")

    stats = {name: profile_counts(rows) for name,rows in data.items()}
    if stats["flip-0"]["unchanged"]!=len(zero) or stats["flip-50"]["flip"]*2!=len(mixed):
        raise ValueError("wrong controlled flip rate")
    if any(s["queries"]!=s["distinct"] for s in stats.values()):
        raise ValueError("duplicate requests in a matched profile")

    ordered = "\n".join(f"{s}\t{e}" for s,e in map(source_key,zero))+"\n"
    match = records(directory/"pairs.tsv")
    by_stratum = Counter((p["original"],p["k"],p["slack"],p["position"]) for p in match)
    write_rows(directory/"strata.tsv", [dict(distance=d,k=k,slack=s,position=p,pairs=n)
                                      for (d,k,s,p),n in sorted(by_stratum.items())])
    return dict(profiles=stats, ordered_key_sha256=sha256(ordered.encode()).hexdigest(),
                pair_sha256=digest(directory/"pairs.tsv"), warm_queries=len(warm),
                support_sha256=digest(directory/"support.tsv"),
                available_matched_requests=sum(int(r["matched_target_thresholds"])
                                               for r in records(directory/"support.tsv")),
                total_flipping_target_thresholds=sum(int(r["flipping_target_thresholds"])
                                                     for r in records(directory/"support.tsv")))


def experiment(args, bench, generator, directory, graph, cpu):
    graph_dir = directory/graph
    graph_dir.mkdir()
    graph_args, graph_hash, pool_hash, prior_protocol = freeze(graph,graph_dir)
    results, support = [], []
    for group in args.groups:
        root = graph_dir/f"group-{group}"
        root.mkdir()
        source = root/"sources.txt"
        shutil.copyfile(graph_dir/f"sources-{group}.txt",source)
        seed = 39623+group+31*GRAPHS.index(graph)
        capped(cpu,[generator,*graph_args,source,str(seed),str(args.max_queries),root],180)
        receipt = dict(graph=graph,group=group,graph_sha256=graph_hash,source_sha256=digest(source),
                       frozen_pool_sha256=pool_hash,prior_protocol_sha256=prior_protocol,seed=seed,cpu=cpu)
        if (root/"flip-0-requests.tsv").exists():
            receipt.update(verify_matching(root))
            warm = root/"warm-requests.tsv" if receipt["warm_queries"] else "-"
            for profile in PROFILES:
                f = root/f"{profile}-requests.tsv"
                result = cell(args,bench,graph_args,graph,group,root,cpu,profile,f,warm,args.suite)
                if result:
                    results.append(result)
            row = receipt["profiles"]["flip-50"]
            support.append(dict(graph=graph,group=group,mixed_requests=row["queries"],flips=row["flip"],
                fault_keys=row["fault_keys"],available=receipt["available_matched_requests"],
                enumerated=receipt["total_flipping_target_thresholds"],seed=seed))
        else:
            receipt.update(status="insufficient-reciprocal-matches", support_sha256=digest(root/"support.tsv"))
        (root/"receipt.json").write_text(json.dumps(receipt, indent=2)+"\n")
    return results,support


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpus", nargs=2, type=int, default=(12,30))
    parser.add_argument("--graphs", nargs="+", choices=GRAPHS, default=GRAPHS)
    parser.add_argument("--groups", nargs="+", type=int, choices=(1,2), default=(1,2))
    parser.add_argument("--max-queries", type=int, default=10000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--suite", choices=("all","indexed"), default="all")
    parser.add_argument("--output", type=Path, default=BASE/"paired")
    args = parser.parse_args()
    if args.max_queries<4 or args.repeats<1:
        parser.error("need at least four queries and a positive number of rounds")
    available = set(os.sched_getaffinity(0))
    if len(set(args.cpus))!=2 or not set(args.cpus)<=available:
        parser.error("provide two different available CPU numbers")
    siblings = [Path(f"/sys/devices/system/cpu/cpu{n}/topology/thread_siblings_list").read_text()
                for n in args.cpus]
    if len(set(siblings))!=2:
        parser.error("choose separate physical cores")

    directory = (ROOT/args.output).resolve()
    directory.mkdir(parents=True)
    bench, generator, protocol = compile_tools(directory)
    protocol.update(graphs=args.graphs,groups=args.groups,cap=6,max_queries=args.max_queries,
        repeats=args.repeats,cpus=dict(zip(GRAPHS,args.cpus)),methods=METHODS if args.suite=="all" else INDEXED)
    (directory/"protocol.json").write_text(json.dumps(protocol,indent=2)+"\n")
    paths, support = [], []
    with ThreadPoolExecutor(max_workers=len(args.graphs)) as workers:
        tasks = {g: workers.submit(experiment,args,bench,generator,directory,g,args.cpus[GRAPHS.index(g)])
                 for g in args.graphs}
        for future in tasks.values():
            measured, audited = future.result()
            paths.extend(measured)
            support.extend(audited)
    summarize(paths,directory)
    if support:
        write_rows(directory/"matching.tsv",support)
    expected = len(args.graphs)*len(args.groups)*len(PROFILES)
    (directory/"coverage.json").write_text(json.dumps(dict(expected=expected,verified=len(paths),
        complete=len(paths)==expected),indent=2)+"\n")
    return 0 if expected==len(paths) else 1


if __name__ == "__main__":
    raise SystemExit(main())
