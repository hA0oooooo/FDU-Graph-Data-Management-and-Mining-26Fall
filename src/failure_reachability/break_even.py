"""Compare native single-edge-failure indexes over cumulative request prefixes."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess

from review_eval import FLAGS, GRAPHS, MEMORY, ROOT, digest, freeze, output, records, run, write_rows

HERE = Path("src/failure_reachability")
BASE = Path("cache/failure-reachability/break-even")
OLD = Path("cache/failure-reachability/review-validation/paired")
LIB = Path("cache/esti/libesti-fault.so")
INDEXED = ("direct-rank", "ssrp-separator", "dso-near-tail", "subtree-repair")
ONLINE = ("bidirectional", "online-lru", "esti-filter", "double-witness")
METHODS = INDEXED + ONLINE + ("grouped",)
CHECKPOINTS = (100, 1000, 5000, 10000, 15000, 20000, 30000, 50000, 100000, 250000, 1000000)


def compile_run(directory):
    bench = directory / "break-even"
    gen = directory / "workload"
    env = {**os.environ, "OMP_NUM_THREADS": "1"}
    run(["g++", *FLAGS, HERE / "break_even.cpp", LIB, "-o", bench], env=env)
    run(["g++", *FLAGS, HERE / "review_queries.cpp", "-o", gen], env=env)
    sources = [
        HERE / f for f in ("break_even.cpp", "break_even.py", "review_queries.cpp", "online_fault_cache.hpp",
                          "review_eval.py", "rank.hpp", "compact.hpp", "algorithm.hpp")
    ]
    sources += [Path("src/baselines/failure/replacement.hpp"), Path("src/baselines/failure/subtree.hpp"),
                Path("src/benchmark/graph.hpp"), LIB]
    for source in sources:
        if source.suffix==".so" or not (ROOT/source).is_file():
            continue
        archived=directory/"source"/source
        archived.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/source,archived)
    return bench, gen, dict(
        git_head=output(["git", "rev-parse", "HEAD"]), compiler=output(["g++", "--version"]).splitlines()[0],
        flags=FLAGS, files={str(p): digest(ROOT/p) for p in sources if (ROOT/p).is_file()},
        binaries={p.name: digest(p) for p in (bench, gen)}, cap=6,
        memory_limit_bytes=MEMORY, threads_per_process=1,
        hot_phase="full workload replay after cold run and a different 128-query warm-up, indexes only",
        cold_phase="one cold construction and continuous prefixes, grouped independently plans each prefix",
        oracle="review_queries bounded forward BFS on canonical graph with failed CSR edge skipped",
        input_columns=["source", "target", "k", "failed", "from", "to"],
        answer_columns=["original", "deleted"], early_stop_query_storage="common answer vector",
        workspace_accounting="recorded after full sequential stream or independently for grouped prefix",
        known_search="fixed 12-ball capacity LRU with no lookahead or adaptation",
    )



def reuse_bench(directory, prior):
    protocol=json.loads((prior/"protocol.json").read_text())
    for name, expected in protocol["binaries"].items():
        original=prior/name
        if digest(original)!=expected:
            raise ValueError(f"parent benchmark fingerprint changed: {name}")
        shutil.copy2(original,directory/name)
    archive=prior/"source"
    if archive.is_dir():
        shutil.copytree(archive,directory/"source")
    protocol["analysis_sha256"]=digest(ROOT/HERE/"break_even.py")
    return directory/"break-even",directory/"workload",protocol


def capped(cpu, cmd, timeout):
    run(["timeout", "-k", "8s", f"{timeout}s", "taskset", "-c", str(cpu),
         "prlimit", f"--as={MEMORY}", "--", *cmd])


def freeze_unique(source, target, limit, parent=None):
    seen = set()
    prefix = sha256()
    with source.open() as f, target.open("w") as out:
        header = next(f)
        out.write(header)
        prefix.update(header.encode())
        if parent:
            parent_flow, parent_status = parent
            with parent_flow.open() as old:
                if next(old)!=header:
                    raise ValueError("extension header differs from verified prefix")
                for line in old:
                    s, t, k, edge, *_ = map(int,line.split())
                    key = s,t,k,edge
                    if key in seen:
                        raise ValueError("verified parent stream has duplicate requests")
                    seen.add(key)
                    out.write(line)
                    prefix.update(line.encode())
            if len(seen)!=parent_status["checkpoints"][-1] or prefix.hexdigest()!=parent_status["workload_sha256"]:
                raise ValueError("verified parent length or bytes changed")
            if len(seen)>=limit:
                raise ValueError("requested extension does not exceed parent prefix")
        for line in f:
            s, t, k, edge, *_ = map(int, line.split())
            key = s, t, k, edge
            if key in seen:
                continue
            seen.add(key)
            out.write(line)
            if len(seen) == limit:
                break
    if len(seen) != limit:
        raise ValueError(f"{source}: wanted {limit} distinct requests, found {len(seen)}")


def measure_input(path, graph, group, profile):
    source_keys, find_keys, complete = set(), set(), set()
    counts = {"original_no": 0, "unchanged": 0, "stretch": 0, "flip": 0}
    query_hash, answer_hash = sha256(), sha256()
    data = records(path)
    output_rows = []
    for q, r in enumerate(data, 1):
        s, t, k, e, u, v, d, after = map(int, r.values())
        source_keys.add(s)
        find_keys.add((s, e))
        complete.add((s, t, k, e))
        query_hash.update(f"{s}\t{t}\t{k}\t{e}\t{u}\t{v}\n".encode())
        answer_hash.update(f"{d}\t{after}\n".encode())
        label = "original_no" if d > k else "unchanged" if d == after else "stretch" if after <= k else "flip"
        counts[label] += 1
        if q in CHECKPOINTS or q == len(data):
            output_rows.append(dict(graph=graph, group=group, profile=profile, queries=q,
                sources=len(source_keys), distinct=len(complete), fault_keys=len(find_keys),
                **counts, requests_sha256=query_hash.hexdigest(), answers_sha256=answer_hash.hexdigest()))
    return output_rows


def check_timings(path, checkpoints, rounds, methods, with_warm):
    observed = {(r["phase"], r["method"], int(r["round"]), int(r["queries"])) for r in records(path)}
    expected = {("cold", m, i, n) for m in methods for i in range(rounds) for n in checkpoints}
    if with_warm:
        expected |= {("warm-replay", m, i, checkpoints[-1]) for m in methods if m in INDEXED for i in range(rounds)}
    if observed != expected or len(observed) != len(records(path)):
        raise ValueError(f"{path}: incomplete or duplicate timing rows")


def cell(args, bench, graph_args, graph, group, root, cpu, profile, workload, warm, suite):
    path = root / f"{profile}.tsv"
    picked = METHODS if suite == "all" else INDEXED[:-1] if suite == "smoke" else INDEXED
    start = dict(graph=graph, group=group, profile=profile, status="running", methods=picked)
    status = root / f"{profile}.json"
    status.write_text(json.dumps(start, indent=2) + "\n")
    stats = measure_input(workload, graph, group, profile)
    if not stats:
        status.write_text(json.dumps({**start, "status": "unsupported-nonempty-workload"}, indent=2)+"\n")
        return None
    write_rows(root / f"{profile}-input.tsv", stats)
    checkpoint = [r["queries"] for r in stats]
    cmd = [bench, *graph_args, root/"sources.txt", workload, warm, path, str(args.repeats), suite]
    try:
        capped(cpu, cmd, 300)
        check_timings(path, checkpoint, args.repeats, picked, warm != "-")
    except (ValueError, subprocess.CalledProcessError) as error:
        status.write_text(json.dumps({**start, "status": "failed",
            "reason": str(error).replace(str(ROOT), ".")}, indent=2)+"\n")
        print(f"{graph} {group} {profile}: {error}", flush=True)
        return None
    status.write_text(json.dumps({**start, "status": "verified", "checkpoints": checkpoint,
        "requests_sha256": stats[-1]["requests_sha256"], "answers_sha256": stats[-1]["answers_sha256"],
        "workload_sha256": digest(workload), "warm_sha256": digest(warm) if warm != "-" else None},
        indent=2)+"\n")
    print(f"{graph} {group} {profile}: {checkpoint[-1]} requests, {len(picked)} methods, {args.repeats} rounds", flush=True)
    return path


def experiment(args, bench, gen, base, graph, cpu):
    graph_dir = base/graph
    graph_dir.mkdir()
    graph_args, graph_hash, pool_hash, protocol_hash = freeze(graph, graph_dir)
    receipts = dict(cpu=cpu, graph_sha256=graph_hash, source_pool_sha256=pool_hash,
                    old_protocol_sha256=protocol_hash, groups=[])
    paths = []
    for group in args.groups:
        source = graph_dir/f"sources-{group}.txt"
        anchor = ROOT/OLD/graph/f"sources-{group}.txt"
        if anchor.exists() and digest(anchor) != digest(source):
            raise ValueError(f"{graph} source group disagrees with its earlier anchor")
        root = graph_dir/f"group-{group}"
        root.mkdir()
        shutil.copyfile(source, root/"sources.txt")
        long_seed = 782944 + 31*GRAPHS.index(graph) + group
        stress_seed = 964335 + 31*GRAPHS.index(graph) + group
        large = root/"natural-flow"
        small = root/"stress-flow"
        seed_args = [*graph_args, source, "6"]
        parent = None
        parent_count = 0
        if args.append_after:
            prior=ROOT/args.append_after/graph/f"group-{group}"
            prior_status=json.loads((prior/"natural.json").read_text())
            if prior_status["status"]!="verified" or digest(prior/"sources.txt")!=digest(source):
                raise ValueError(f"{graph} group {group}: missing matching verified parent")
            parent=(prior/"natural-flow/natural-unique.tsv",prior_status)
            parent_count=prior_status["checkpoints"][-1]
            if parent_count>=args.queries:
                raise ValueError("extension must be longer than its verified parent")
            long_seed+=1000001
        capped(cpu, [gen,*seed_args,str(long_seed),large,"generate",
                     str(max(81,(args.queries-parent_count)//16+35))],300)
        natural=large/"natural-unique.tsv"
        freeze_unique(large/"natural.tsv",natural,args.queries,parent)
        capped(cpu, [gen,*seed_args,str(stress_seed),small,"generate","80"],300)
        warm=small/"natural.tsv"
        info=dict(group=group,source_sha256=digest(source),natural_seed=long_seed,
                  stress_seed=stress_seed,natural_sha256=digest(natural))
        if parent:
            info.update(parent_count=parent_count,verified_prefix_sha256=parent[1]["workload_sha256"])
        receipts["groups"].append(info)
        (graph_dir/"receipt.json").write_text(json.dumps(receipts, indent=2)+"\n")
        profiles = [("natural", natural)]
        if args.conditioned:
            profiles.extend((name, small/f"{name}.tsv") for name in ("flip-50","repeated"))
        for profile, file in profiles:
            if not file.exists():
                (root/f"{profile}.json").write_text(json.dumps(dict(profile=profile, graph=graph, group=group,
                    status="unsupported-nonempty-workload"), indent=2)+"\n")
                continue
            result = cell(args, bench, graph_args, graph, group, root, cpu, profile, file, warm, args.suite)
            if result:
                paths.append(result)
    return paths



def stable_prefix(observed):
    record=dict(previous_failing_queries="",first_verified_queries="",confirmed_at_queries="",
                max_queries=observed[-1][0])
    record["status"]="single-last-pass" if observed[-1][1] else "right-censored"
    for i, (q, has_lead) in enumerate(observed[:-1]):
        if has_lead and observed[i+1][1]:
            record.update(status="stable-observed", first_verified_queries=q,
                confirmed_at_queries=observed[i+1][0],
                previous_failing_queries=max((x for x,passed in observed[:i] if not passed),default=0))
            break
    return record


def summarize(paths, directory):
    aggregate, comparisons, crossover = [], [], []
    envelopes, envelope_crossovers = [], []
    median = statistics.median
    for path in sorted(paths):
        graph, group, profile = path.parent.parent.name, int(path.parent.name.split("-")[-1]), path.stem
        identity = dict(graph=graph, group=group, profile=profile)
        measurements = {}
        for row in records(path):
            tag = row["phase"], row["method"], int(row["queries"])
            measurements.setdefault(tag, []).append(row)
        for (phase, method, count), rows in sorted(measurements.items()):
            n = lambda k: median(int(r[k]) for r in rows)
            total = median(int(r["build_ns"])+int(r["query_ns"]) for r in rows)
            aggregate.append(dict(**identity, phase=phase, method=method, queries=count, build_ns=n("build_ns"),
                query_ns=n("query_ns"), query_ns_per_request=n("query_ns")/count,
                total_ns=total, index_bytes=n("index_bytes"), workspace_bytes=n("workspace_bytes"),
                peak_kib=max(int(r["peak_kib"]) for r in rows), hits=n("hits"), warmup=n("warmup")))
        thresholds, ready = {}, {}
        for phase, method, count in sorted(measurements):
            if phase!="cold" or method=="direct-rank":
                continue
            ref = {r["round"]: int(r["build_ns"])+int(r["query_ns"])
                   for r in measurements[phase, method, count]}
            direct = {r["round"]: int(r["build_ns"])+int(r["query_ns"])
                      for r in measurements[phase, "direct-rank", count]}
            differences = [direct[k]-ref[k] for k in sorted(direct)]
            wins = sum(d<0 for d in differences)
            comparisons.append(dict(**identity, baseline=method, queries=count, faster_rounds=wins,
                rounds=len(differences), median_diff_ns=median(differences),
                min_diff_ns=min(differences), max_diff_ns=max(differences)))
            thresholds.setdefault(method, []).append(count)
            ready[method,count] = wins*5>=len(differences)*4 and median(differences)<0
        for method, counts in thresholds.items():
            crossover.append(dict(**identity, baseline=method,
                **stable_prefix([(q,ready[method,q]) for q in counts])))
        families = {"indexed": INDEXED[1:], "online": ONLINE, "batch": ONLINE+("grouped",)}
        cold_sizes = sorted(q for phase, method, q in measurements if phase=="cold" and method=="direct-rank")
        for family, eligible in families.items():
            observed = []
            for count in cold_sizes:
                results = {}
                for method in eligible:
                    rows=measurements.get(("cold",method,count))
                    if rows:
                        results[method]={r["round"]:int(r["build_ns"])+int(r["query_ns"]) for r in rows}
                if not results:
                    continue
                best=min(results,key=lambda m:median(results[m].values()))
                ref=results[best]
                direct={r["round"]:int(r["build_ns"])+int(r["query_ns"])
                        for r in measurements["cold","direct-rank",count]}
                differences=[direct[i]-ref[i] for i in sorted(direct)]
                wins=sum(d<0 for d in differences)
                ready_now = wins*5>=len(differences)*4 and median(differences)<0
                envelopes.append(dict(**identity, family=family, queries=count, baseline=best,
                    faster_rounds=wins, rounds=len(differences), median_diff_ns=median(differences),
                    direct_total_ns=median(direct.values()), baseline_total_ns=median(ref.values())))
                observed.append((count,ready_now))
            if observed:
                envelope_crossovers.append(dict(**identity,family=family,**stable_prefix(observed)))

    if aggregate:
        write_rows(directory/"summary.tsv", aggregate)
        write_rows(directory/"paired.tsv", comparisons)
        write_rows(directory/"crossover.tsv", crossover)
        if envelopes:
            write_rows(directory/"envelope.tsv", envelopes)
            write_rows(directory/"envelope-crossover.tsv", envelope_crossovers)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpus", nargs=3, type=int, default=(12,30,38))
    parser.add_argument("--graphs", nargs="+", choices=GRAPHS, default=GRAPHS)
    parser.add_argument("--groups", nargs="+", type=int, choices=(1,2), default=(1,2))
    parser.add_argument("--queries", type=int, default=50000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--suite", choices=("all","indexed","smoke"), default="all")
    parser.add_argument("--conditioned", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--output", type=Path, default=BASE/"curves")
    parser.add_argument("--append-after", type=Path,
                        help="preserve and append to a verified natural stream from a previous output")
    args=parser.parse_args()
    if args.queries<=16*80 or args.repeats<=0:
        parser.error("choose at least 1281 requests and a positive repeat count")
    available=set(os.sched_getaffinity(0))
    if len(set(args.cpus))!=3 or not set(args.cpus)<=available:
        parser.error("provide three different available CPU numbers")
    siblings=[Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list").read_text()
              for cpu in args.cpus]
    if len(set(siblings))!=3:
        parser.error("CPU choices must correspond to different physical cores")
    directory=(ROOT/args.output).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if (directory/"protocol.json").exists():
        parser.error("choose a fresh output path to preserve existing measurements")
    if args.append_after:
        bench,gen,protocol=reuse_bench(directory,ROOT/args.append_after)
    else:
        bench,gen,protocol=compile_run(directory)
    protocol.update(queries=args.queries, repeats=args.repeats, suite=args.suite, groups=list(args.groups),
        conditioned=args.conditioned, cpus=dict(zip(GRAPHS,args.cpus)),
        extension_parent=str(args.append_after) if args.append_after else None,
        indexed_methods=INDEXED, deployment_online=ONLINE, deployment_batch=("grouped",))
    (directory/"protocol.json").write_text(json.dumps(protocol, indent=2)+"\n")
    paths=[]
    with ThreadPoolExecutor(max_workers=len(args.graphs)) as workers:
        tasks=[workers.submit(experiment,args,bench,gen,directory,g,args.cpus[GRAPHS.index(g)])
               for g in args.graphs]
        for result in as_completed(tasks):
            paths.extend(result.result())
            summarize(paths,directory)
    expected=len(args.graphs)*len(args.groups)*(3 if args.conditioned else 1)
    (directory/"coverage.json").write_text(json.dumps(dict(expected=expected,
        verified=len(paths), complete=len(paths)==expected),indent=2)+"\n")
    return 0 if len(paths)==expected else 1


if __name__=="__main__":
    raise SystemExit(main())
