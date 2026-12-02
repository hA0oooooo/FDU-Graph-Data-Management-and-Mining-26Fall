"""Paired build, mixed-query, memory-budget and source-transfer measurements."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from demand_profile import (CPU, EMPTY, GRAPHS, MEMORY, OLD, PAIRS, checked_process,
                            graph_inputs, json_file, read_one, rotate)
from hotspot import ROOT, compile_tool, digest, read_rows, write_rows

PRIOR = ROOT / "output/adaptive-radius/demand-profile"
OUTPUT = ROOT / "output/adaptive-radius/benchmark"
MAIN_GRAPHS = ("web-BerkStan", "wiki-Talk", "p2p-Gnutella31", "wiki-Vote")
BUDGET_GRAPHS = ("web-BerkStan", "wiki-Talk", "email-EuAll")
REPEAT_GRAPHS = ("wiki-Talk", "p2p-Gnutella31")
METHODS = ("bibfs", "adaptive-demand", "uniform-global")
CAPPED = ("adaptive-demand-3", "uniform-global-3")
EXTERNAL = ("kreach", "vcrea-plus")
BUDGETS = (1, 2, 4, 8)
HOLDOUTS = ("holdout-1", "holdout-2", "holdout-3")
SEEDS = {"web-BerkStan": 31093, "wiki-Talk": 31153}
FIT_FILES = ("fit.tsv", "radii.tsv", "candidates.tsv", "directions.tsv", "validation.tsv")


def save_rows(path, rows):
    """Atomic, union-of-columns TSV; a missing external measurement stays missing."""
    keys = dict.fromkeys(key for row in rows for key in row)
    tmp = path.with_suffix(".part")
    write_rows(tmp, [{key: row.get(key, "NA") for key in keys} for row in rows])
    tmp.replace(path)


def prepare_holdouts(out, graph, source):
    work, edges, nodes, hashes = source
    existing_sources = set()
    for path in work.rglob("*.tsv"):
        for query in read_rows(path):
            if "s" in query:
                existing_sources.add(int(query["s"]))
    prior = work / "prior-sources.txt"
    if prior.exists():
        existing_sources.update(map(int, prior.read_text().split()))
    excluded = "".join(f"{s}\n" for s in sorted(existing_sources))
    root = out / "workloads"
    root.mkdir(parents=True, exist_ok=True)
    if graph == "email-EuAll":
        folder = PRIOR / "workloads" / graph
        existing = json.loads((folder / "manifest.json").read_text())
        assert existing["graph_sha256"] == hashes["graph_sha256"]
        assert (folder / "excluded.txt").read_text() == excluded
    else:
        folder = root / graph
        if not folder.exists():
            with TemporaryDirectory(dir=root) as staging:
                fresh = Path(staging) / graph
                fresh.mkdir()
                (fresh / "excluded.txt").write_text(excluded)
                subprocess.run([compile_tool("workloads"), str(nodes), edges,
                                fresh / "excluded.txt", fresh, "confirm", str(SEEDS[graph])], check=True)
                fresh.rename(folder)
        assert (folder / "excluded.txt").read_text() == excluded
    manifest = {}
    for split in HOLDOUTS:
        path = folder / f"{split}.tsv"
        rows = read_rows(path)
        sources = {int(row["s"]) for row in rows}
        if not sources or sources & existing_sources:
            raise ValueError(f"holdout sources overlap or missing: {graph}/{split}")
        existing_sources.update(sources)
        classes = dict(within=0, beyond=0, unreachable=0)
        for row in rows:
            d, k = int(row["d"]), int(row["k"])
            classes["unreachable" if d < 0 else "beyond" if d > k else "within"] += 1
        manifest[split] = dict(sha256=digest(path), queries=len(rows), sources=len(sources), **classes)
    if graph == "email-EuAll":
        assert manifest == existing["splits"]
    else:
        json_file(folder / "manifest.json", dict(seed=SEEDS[graph], splits=manifest,
                  exclusion_sha256=digest(folder / "excluded.txt"), graph_sha256=hashes["graph_sha256"]))
    return folder, manifest


def compile_measurement():
    """Keep the original formal binary available for checking old measurements."""
    src = ROOT / "src/radius"
    inputs = [src / "hotspot.cpp", *sorted(src.glob("*.hpp")), ROOT / "src/benchmark_metrics.hpp"]
    inputs = [p for p in inputs if not p.name.startswith(".")]
    cache = ROOT / "cache/radius/benchmark"
    cache.mkdir(parents=True, exist_ok=True)
    binary = cache / "hotspot"
    fingerprints = {p.name: digest(p) for p in inputs}
    manifest = cache / "compiler-inputs.json"
    if not binary.exists() or not manifest.exists() or json.loads(manifest.read_text()) != fingerprints:
        with TemporaryDirectory(dir=cache) as tmp:
            new = Path(tmp) / "hotspot"
            subprocess.run(["g++", "-O3", "-std=c++17", src / "hotspot.cpp", "-o", new], check=True)
            new.replace(binary)
        manifest.write_text(json.dumps(fingerprints, sort_keys=True) + "\n")
    return binary, fingerprints


def fit(binary, dest, graph, source, method, bpv, config=None):
    work, edges, nodes, hashes = source
    if method == "bibfs":
        return dict(build_s=0., index_bytes=0, candidates=0, training_s=0., probe_s=0.,
                    choose_s=0., validation_s=0., encode_s=0., probe_scans=0,
                    build_peak_kib=0, config_sha256=EMPTY, table_sha256=EMPTY, candidate_sha256=EMPTY)
    mode = "measure-build" if config else "measure-fit"
    identity = dict(graph=graph, method=method, budget_bpv=bpv, inputs=hashes,
                    config=digest(config) if config else None)
    receipt = checked_process(binary, dest, [mode, method, str(nodes), edges, work, None,
                              config or "-", str(nodes * bpv), "-1", "trace"], identity, FIT_FILES)
    fit_row = {k: float(v) if k.endswith("_s") else int(v) for k, v in read_one(dest / "fit.tsv").items()}
    assert fit_row["index_bytes"] <= nodes * bpv
    return dict(**fit_row, build_peak_kib=int((dest / "peak_kib.txt").read_text()),
                config_sha256=digest(dest / "radii.tsv"), table_sha256=receipt["table_sha256"],
                candidate_sha256=digest(dest / "candidates.tsv"))


def measure(binary, dest, method, source, query, fit_dir, built, common):
    _, edges, nodes, hashes = source
    bpv = common["budget_bpv"]
    config = fit_dir / "radii.tsv" if method != "bibfs" else "-"
    if method != "bibfs":
        assert digest(config) == built["config_sha256"]
    # Pre-frozen holdouts use the ordinary mixed-order timing window, too.
    file_hash = digest(query)
    identity = dict(**common, query=file_hash, config=built["config_sha256"],
                    table=built["table_sha256"], graph_sha256=hashes["graph_sha256"])
    result = checked_process(binary, dest, ["measure-eval", method, str(nodes), edges, query,
                             None, config, str(nodes * bpv), "-1", "trace"], identity,
                             ("query.tsv", "answers.tsv", "details.tsv", "groups.tsv", "mechanism.tsv"))
    row = read_one(dest / "query.tsv")
    truth = read_rows(query)
    expected = [int(0 <= int(q["d"]) <= int(q["k"])) for q in truth]
    actual = [int(q["yes"]) for q in read_rows(dest / "answers.tsv")]
    details = read_rows(dest / "details.tsv")
    if expected != actual or [int(d["yes"]) for d in details] != expected:
        raise ValueError(f"wrong answers: {dest}")
    group = read_rows(dest / "groups.tsv")
    mechanism = read_rows(dest / "mechanism.tsv")
    assert int(row["queries"]) == len(truth) and int(row["repeats"]) == 5
    assert int(row["index_bytes"]) == built["index_bytes"]
    assert result["table_sha256"] == built["table_sha256"]
    assert len(group) == len(mechanism) == 9
    assert sum(int(r["scans"]) for r in details) == int(row["scans"])
    assert sum(int(r["positives"]) for r in mechanism) == sum(expected)
    assert sum(int(r["certified_true"]) for r in mechanism) == int(row["certified_true"])
    assert all(int(r["lookups"]) == sum(int(r[k]) for k in ("certified_true", "pruned", "unresolved"))
               for r in mechanism)
    for key in ("queries", "scans"):
        totals = {(r["k"], r["class"]): int(r[key]) for r in group}
        assert {(r["k"], r["class"]): int(r[key]) for r in mechanism} == totals
        assert sum(totals.values()) == int(row[key])
    result = dict(**common, **built, queries=len(truth), sources=len({q["s"] for q in truth}),
                  nodes=nodes, graph_sha256=hashes["graph_sha256"], query_sha256=file_hash,
                  details_sha256=digest(dest / "details.tsv"), mismatches=0,
                  mean_us=int(row["batch_ns"]) / len(truth) / 1000,
                  batch_ns=int(row["batch_ns"]), scans=int(row["scans"]),
                  certified_true=int(row["certified_true"]), ready_kib=int(row["ready_rss_kib"]),
                  query_peak_kib=int((dest / "peak_kib.txt").read_text()), restore_s=float(row["setup_s"]),
                  cap_enforced=1, raw_path=str(dest.relative_to(ROOT)))
    return result, [dict(**common, **m) for m in mechanism]


def fixed_four(out, binary, sources):
    historical = {(r["graph"], r["method"]): r for r in read_rows(PRIOR / "construction.tsv")
                  if r["pair"] == "1"}
    rows = []
    for graph in GRAPHS:
        for method in ("adaptive-full", "adaptive-global", "adaptive-demand"):
            config = OLD / graph / "adaptive/radii.tsv"
            dest = out / "checks" / graph / method
            built = fit(binary, dest / "fit", graph, sources[graph], method, 4, config)
            prev = historical[graph, method]
            for key in ("config_sha256", "candidate_sha256", "table_sha256"):
                assert built[key] == prev[key], (key, graph, method)
            for key in ("index_bytes", "probe_scans"):
                assert built[key] == int(prev[key]), (key, graph, method)
            common = dict(graph=graph, method=method, budget_bpv=4, pair=1, session="fixed", split="benchmark")
            measured, _ = measure(binary, dest / "query", method, sources[graph],
                                  sources[graph][0] / "benchmark.tsv", dest / "fit", built, common)
            prior = PRIOR / "construction" / graph / method / "pair-1/query/details.tsv"
            assert measured["details_sha256"] == digest(prior), (graph, method)
            rows.append(measured)
    save_rows(out / "fixed-construction.tsv", rows)


def study_schedule():
    for graph in MAIN_GRAPHS:
        methods = METHODS + CAPPED
        if graph == "wiki-Vote":
            methods = ("bibfs", "kreach", "adaptive-demand", "uniform-global",
                       "vcrea-plus", "adaptive-demand-3", "uniform-global-3")
        yield "main", graph, 4, methods
    for graph in BUDGET_GRAPHS:
        for bpv in BUDGETS:
            if bpv == 4 and graph in MAIN_GRAPHS:
                continue
            yield "main", graph, bpv, METHODS
    for graph in REPEAT_GRAPHS:
        yield "repeat", graph, 4, METHODS


def block_order(methods, pair):
    # Seven methods need a wider stride to distribute the five replicate positions.
    return rotate(methods, 2 * pair - 1 if len(methods) == 7 else pair)


def do_experiment(out):
    os.sched_setaffinity(0, {CPU})
    os.environ["KHOP_QUERY_REPEATS"] = "5"
    binary, cpp_inputs = compile_measurement()
    sources = {g: graph_inputs(g) for g in (*GRAPHS, "email-EuAll")}
    workloads = {g: prepare_holdouts(out, g, sources[g]) for g in BUDGET_GRAPHS}
    sessions = dict(graphs=MAIN_GRAPHS, budgets=BUDGETS, budget_graphs=BUDGET_GRAPHS,
                    methods=METHODS, capped=CAPPED, external=EXTERNAL, repeated=REPEAT_GRAPHS)
    protocol = dict(cpu=CPU, memory_gib=MEMORY, threads=1, pairs=PAIRS, warmup=1, batches=5,
                    binary_sha256=digest(binary), cpp_inputs=cpp_inputs, schedule=sessions,
                    graph_inputs={g: src[3] for g, src in sources.items()},
                    holdouts={g: v[1] for g, v in workloads.items()},
                    source_fingerprints={p: digest(ROOT / p) for p in (
                        "src/radius/radius_benchmark.py", "src/radius/demand_profile.py", "src/radius/hotspot.py",
                        "src/radius/run.py", "src/radius/workloads.cpp")},
                    baseline_anchor="simultaneously resident mixed-order K-Reach and VCRea+ on wiki-Vote",
                    decision="five paired runs, median gain >=0.05 and >=4 improvements")
    json_file(out / "protocol.json", json.loads(json.dumps(protocol)))
    fixed_four(out, binary, sources)
    print("Fixed 4-byte construction and per-query parity verified", flush=True)

    main, mechanisms, frozen = [], [], {}
    for session, graph, bpv, methods in study_schedule():
        src = sources[graph]
        for pair in range(1, PAIRS + 1):
            for position, method in enumerate(block_order(methods, pair), 1):
                prefix = dict(session=session, graph=graph, budget_bpv=bpv, method=method, pair=pair)
                common = dict(**prefix, split="benchmark")
                unit = Path("runs") / session / graph / f"b{bpv}" / method / f"pair-{pair}"
                base = out / unit
                if method in EXTERNAL:
                    from baselines.mixed_query import measure_external
                    measured = measure_external(out / "anchors", method, pair, graph=graph, cpu=CPU)
                    assert measured["graph_sha256"] == src[3]["graph_sha256"]
                    assert measured["query_sha256"] == src[3]["benchmark"] and int(measured["mismatches"]) == 0
                    main.append({**measured, **common, "nodes": src[2], "cap_enforced": 0, "position": position})
                    continue
                built = fit(binary, base / "fit", graph, src, method, bpv)
                if method in CAPPED:
                    assert built["candidates"] <= 3
                frozen[str(unit)] = built
                result, counts = measure(binary, base / "query", method, src, src[0] / "benchmark.tsv",
                                         base / "fit", built, common)
                main.append(dict(**result, position=position))
                mechanisms.extend(counts)
        save_rows(out / "main.tsv", main)
        save_rows(out / "mechanism.tsv", mechanisms)
        print("Verified", session, graph, bpv, "bytes/vertex", flush=True)

    json_file(out / "frozen.json", frozen)
    transfer = []
    for graph in BUDGET_GRAPHS:
        src = sources[graph]
        folder, manifest = workloads[graph]
        for bpv in BUDGETS:
            for split in HOLDOUTS:
                query = folder / f"{split}.tsv"
                assert digest(query) == manifest[split]["sha256"]
                for pair in range(1, PAIRS + 1):
                    for method in block_order(METHODS, pair):
                        unit = Path("runs/main") / graph / f"b{bpv}" / method / f"pair-{pair}"
                        dest = out / "transfer" / graph / f"b{bpv}" / split / method / f"pair-{pair}"
                        common = dict(session="main", graph=graph, budget_bpv=bpv, method=method,
                                      pair=pair, split=split)
                        result, counts = measure(binary, dest, method, src, query, out / unit / "fit",
                                                  frozen[str(unit)], common)
                        transfer.append(result)
                        mechanisms.extend(counts)
            save_rows(out / "transfer.tsv", transfer)
            save_rows(out / "mechanism.tsv", mechanisms)
            print("Verified holdouts", graph, bpv, "bytes/vertex", flush=True)
    expected = sum(len(methods) * PAIRS for _, _, _, methods in study_schedule())
    assert len(main) == expected and len(transfer) == len(BUDGET_GRAPHS) * len(BUDGETS) * len(HOLDOUTS) * len(METHODS) * PAIRS
    assert len(mechanisms) == (len(main) - len(EXTERNAL) * PAIRS + len(transfer)) * 9
    print(f"Verified {len(main)} main deployments and {len(transfer)} frozen-profile holdout batches", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with (out / ".run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        do_experiment(out)
