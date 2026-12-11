"""Run the paired three-constructor, two-workspace comparison at H=6."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import os
from pathlib import Path
from statistics import median
import subprocess

from bounded_build import FLAGS, HERE, OUT, digest, rows, save, table

ALGORITHMS = ("direct", "support", "subtree")
WORKSPACES = ("global", "bounded")
CONFIGS = tuple(product(WORKSPACES, ALGORITHMS))
COHORTS = ("targeted", "general")
PREFIX = "factorial-"
WORK = Path("cache/failure-reachability/local-factorial")
CPP = HERE / "local_factorial.cpp"
MAX_BYTES = 8 * 1024 ** 3


def load(path):
    return json.loads(path.read_text())


def inputs():
    names = ("conditional-inputs.json", "inputs.json",
             "conditional-verification.json", "verification.json")
    paths = [OUT / name for name in names]
    targeted, general, target_checks, general_checks = map(load, paths)
    graphs = {}
    for cohort, book, checks in zip(COHORTS, (targeted, general), (target_checks, general_checks)):
        for graph, spec in book["graphs"].items():
            if cohort == "general" and spec["stage"] != "confirmation":
                continue
            values = {k: spec[k] for k in ("nodes", "edges_sha256")}
            chosen = graphs.setdefault(graph, dict(values, sources=[]))
            if any(chosen[k] != values[k] for k in values):
                raise ValueError("cohorts use different graph identities")
            for source in spec["selected"]:
                if cohort == "general" and source["cohort"] != "new":
                    continue
                root = source["source"]
                chosen["sources"].append(dict(source=root, cohort=cohort, layer=source["layer"],
                    oracle_sha256=checks["oracle_stream_sha256"][graph][str(root)]))
    sources = {(g, s["source"]) for g, spec in graphs.items() for s in spec["sources"]}
    tally = {c: sum(s["cohort"] == c for spec in graphs.values() for s in spec["sources"]) for c in COHORTS}
    if len(sources) != 30 or tally != {"targeted": 18, "general": 12}:
        raise ValueError("unexpected source selection")
    return dict(hops=6, min_nodes=65536, max_probe_arcs=256, rounds=5, oracle_positions_per_source=48,
                address_space_limit_B=MAX_BYTES, flags=FLAGS, graphs=graphs,
                prior_sha256={p.name: digest(p) for p in paths})


def source_hashes():
    deps = subprocess.check_output(["g++", "-MM", *FLAGS, CPP], text=True)
    paths = deps.replace("\\\n", " ").split(":", 1)[1].split()
    files = sorted({Path(p).resolve().relative_to(Path.cwd())
                    for p in [*paths, __file__, HERE / "bounded_build.py"]})
    return {p.as_posix(): digest(p) for p in files}


def run(book, work, cpus):
    siblings = {Path(f"/sys/devices/system/cpu/cpu{core}/topology/thread_siblings_list").read_text()
                for core in cpus}
    if len(siblings) != len(cpus) or not set(cpus) <= os.sched_getaffinity(0):
        raise ValueError("select distinct allowed physical cores")
    work.mkdir(exist_ok=False, parents=True)
    binary = work / "local_factorial"
    subprocess.run(["g++", *FLAGS, CPP, "-o", binary], check=True)

    def measure(graph, spec, cpu):
        edges = Path(f"dataset/prepared/{graph}.edges")
        if digest(edges) != spec["edges_sha256"]:
            raise ValueError(f"noncanonical graph: {graph}")
        dest = work / graph
        dest.mkdir()
        command = ["taskset", "-c", str(cpu), "prlimit", f"--as={MAX_BYTES}", "--", binary,
                   str(spec["nodes"]), edges, dest, *(str(s["source"]) for s in spec["sources"])]
        with (dest / "rounds.tsv").open("w") as handle:
            subprocess.run(command, stdout=handle, check=True, timeout=1500)
        for source in spec["sources"]:
            if digest(dest / f"{source['source']}.tsv") != source["oracle_sha256"]:
                raise ValueError(f"oracle stream identity mismatch: {graph}/{source['source']}")
        print(f"{graph} complete: {len(spec['sources'])} sources", flush=True)
        return [dict(graph=graph, **r) for r in rows(dest / "rounds.tsv")]

    def lane(index, specs):
        return [row for graph, spec in specs for row in measure(graph, spec, cpus[index])]

    schedules = list(book["graphs"].items())
    with ThreadPoolExecutor(max_workers=len(cpus)) as pool:
        jobs = [pool.submit(lane, i, schedules[i::len(cpus)]) for i in range(len(cpus))]
        raw = [row for job in jobs for row in job.result()]
    return raw, digest(binary)


def summaries(book, raw):
    source_rows, comparisons = [], []
    expected = set(product(range(-1, 5), CONFIGS))
    for graph, spec in book["graphs"].items():
        for source in spec["sources"]:
            root = source["source"]
            cell = [r for r in raw if r["graph"] == graph and int(r["source"]) == root]
            measures = {(int(r["round"]), (r["workspace"], r["algorithm"])): r for r in cell}
            if (len(cell) != len(expected) or set(measures) != expected
                    or len({r["index_B"] for r in cell}) != 1
                    or {int(r["oracle_positions"]) for r in cell} != {48}):
                raise ValueError(f"incomplete or inconsistent measurements: {graph}/{root}")
            routes = {r["route"] for r in cell if r["workspace"] == "bounded"}
            if len(routes) != 1 or not routes <= {"local", "fallback"}:
                raise ValueError("workspace dispatch differs between methods")
            route = routes.pop()
            if source["cohort"] == "targeted" and route != "local":
                raise ValueError("targeted ball exceeded the frozen budget")
            label = dict(graph=graph, source=root, cohort=source["cohort"], layer=source["layer"], bounded_route=route)
            reached = {r["reached"] for r in cell if int(r["round"]) == -1}
            if len(reached) != 1:
                raise ValueError("reachable counts differ")
            probe = {int(r["probe_arcs"]) for r in cell if int(r["round"]) == -1 and r["workspace"] == "bounded"}
            if len(probe) != 1 or max(probe) > book["max_probe_arcs"]:
                raise ValueError("unequal graph probes or budget violation")
            for trial, config in measures:
                item = measures[trial, config]
                order = int(item["order"])
                idx = order if trial == -1 else (root % len(CONFIGS) + trial + order) % len(CONFIGS)
                stages = sum(int(item[k]) for k in ("front_ns", "native_ns", "encode_ns", "cleanup_other_ns"))
                if config != CONFIGS[idx] or int(item["build_ns"]) <= 0 or (
                        stages != (int(item["build_ns"]) if trial == -1 else 0)):
                    raise ValueError("order or timing accounting mismatch")
            def values(config, key):
                return [int(measures[t, config][key]) for t in range(5)]
            for config in CONFIGS:
                workspace, algorithm = config
                diag = measures[-1, config]
                wall = values(config, "build_ns")
                source_rows.append(dict(**label, workspace=workspace, algorithm=algorithm, reached=diag["reached"],
                    probe_arcs=diag["probe_arcs"], probe_vertices=diag["probe_vertices"], index_B=diag["index_B"],
                    build_ms=median(wall)/1e6, min_build_ms=min(wall)/1e6, max_build_ms=max(wall)/1e6,
                    median_peak_rss_KiB=median(values(config, "peak_rss_KiB")),
                    max_peak_rss_KiB=max(values(config, "peak_rss_KiB")),
                    median_initial_rss_KiB=median(values(config, "initial_rss_KiB")),
                    **{k: int(diag[k]) for k in ("front_ns", "native_ns", "encode_ns", "cleanup_other_ns")}))
            tests = [(f"{m}:global/bounded", ("global", m), ("bounded", m)) for m in ALGORITHMS]
            tests += [(f"{w}:{m}/direct", (w, m), (w, "direct"))
                      for w, m in product(WORKSPACES, ALGORITHMS[1:])]
            for name, left, right in tests:
                a = values(left, "build_ns")
                b = values(right, "build_ns")
                ratios = [x/y for x, y in zip(a, b)]
                diffs = [x-y for x, y in zip(a,b)]
                native_left = int(measures[-1, left]["native_ns"])
                native_right = int(measures[-1, right]["native_ns"])
                comparisons.append(dict(**label, comparison=name, build_ratio=median(ratios),
                    min_build_ratio=min(ratios), max_build_ratio=max(ratios), delta_ms=median(diffs)/1e6,
                    right_wins=sum(d > 0 for d in diffs), native_ratio=native_left/native_right,
                    native_delta_us=(native_left-native_right)/1e3))
    if len(raw) != 36 * len({(r["graph"],r["source"]) for r in source_rows}):
        raise ValueError("unexpected rows")
    groups = {}
    for row in comparisons:
        for graph in (row["graph"], "all"):
            key = graph, row["cohort"], row["bounded_route"], row["comparison"]
            groups.setdefault(key, []).append(row)
    condensed = []
    for (graph, cohort, route, method), measures in sorted(groups.items()):
        ratios = [r["build_ratio"] for r in measures]
        deltas = [r["delta_ms"] for r in measures]
        greatest = max(measures, key=lambda r: abs(r["delta_ms"]))
        condensed.append(dict(graph=graph, cohort=cohort, route=route, comparison=method,
            sources=len(measures), right_wins=sum(r["right_wins"] for r in measures),
            median_build_ratio=median(ratios), min_build_ratio=min(ratios), max_build_ratio=max(ratios),
            median_delta_ms=median(deltas), median_native_ratio=median(r["native_ratio"] for r in measures),
            median_native_delta_us=median(r["native_delta_us"] for r in measures),
            min_delta_ms=min(deltas), max_delta_ms=max(deltas),
            largest_delta_source=f"{greatest['graph']}/{greatest['source']}", largest_delta_ms=greatest["delta_ms"]))
    return source_rows, comparisons, condensed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "verify"))
    parser.add_argument("--output", type=Path, default=OUT)
    parser.add_argument("--work", type=Path, default=WORK)
    parser.add_argument("--cpus", type=int, nargs="+", default=[8, 9, 10])
    args = parser.parse_args()
    out = args.output
    book_path = out / f"{PREFIX}inputs.json"
    raw_path = out / f"{PREFIX}rounds.tsv"
    receipt_path = out / f"{PREFIX}verification.json"
    artifacts = [out / f"{PREFIX}{name}.tsv" for name in ("sources", "pairs", "summary")]
    book = inputs()
    if args.action == "run":
        if any(p.exists() for p in [book_path, raw_path, receipt_path, *artifacts]):
            parser.error("select a fresh result directory")
        out.mkdir(exist_ok=True, parents=True)
        SHA = source_hashes()
        save(book_path, dict(book, source_sha256=SHA))
        raw, binary_sha = run(book, args.work, args.cpus)
        if SHA != source_hashes():
            raise ValueError("benchmark dependencies changed during run")
        table(raw_path, raw)
        for path, data in zip(artifacts, summaries(book, raw)):
            table(path, data)
        save(receipt_path, dict(source_pairs=30, formal_method_rounds=900, diagnostic_method_rounds=180,
            unique_source_request_positions=1440, compiled_sha256=binary_sha, workers=len(args.cpus),
            compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip(),
            file_sha256={p.name: digest(p) for p in [book_path, raw_path, *artifacts]}))
    else:
        frozen = load(book_path)
        frozen.pop("source_sha256")
        if frozen != book:
            raise ValueError("archived inputs differ from frozen cohorts")
        receipt = load(receipt_path)
        if any(digest(out / name) != sha for name, sha in receipt["file_sha256"].items()):
            raise ValueError("artifact digest mismatch")
        for path, data in zip(artifacts, summaries(book, rows(raw_path))):
            if [{key: str(value) for key, value in r.items()} for r in data] != rows(path):
                raise ValueError(f"derived artifact differs from rounds: {path}")
        print("Verified factorial coverage, paired results and file digests")


if __name__ == "__main__":
    main()
