"""Run or verify paired frontier-resumption experiments on frozen workloads."""
import argparse
import fcntl
import json
import os
import platform
import statistics
import subprocess
from pathlib import Path

import demand_profile
from coverage import query_split
from radius_benchmark import (ROOT, block_order, compile_measurement, digest, fit,
                              graph_inputs, json_file, read_rows, save_rows)
from demand_profile import checked_process, read_one

PILOT = ("web-BerkStan", "wiki-Talk", "p2p-Gnutella31")
METHODS = ("adaptive-demand", "frontier-off", "frontier-fixed", "frontier-budget")
FILES = ("query.tsv", "answers.tsv", "details.tsv", "groups.tsv", "mechanism.tsv")
PAIRS = 5
BUDGET = 4


def receipt(path):
    path = ROOT / path
    saved = json.loads((path / "receipt.json").read_text())
    for name, expected in saved["files"].items():
        if digest(path / name) != expected:
            raise ValueError(f"changed receipt file: {path / name}")
    return path, saved


def read_deployment(row, truth, hashes):
    path, saved = receipt(row["query_path"])
    fit_path, fitted = receipt(row["fit_path"])
    query = read_one(path / "query.tsv")
    fit_row = read_one(fit_path / "fit.tsv")
    answers = [r["yes"] for r in read_rows(path / "answers.tsv")]
    details = read_rows(path / "details.tsv")
    groups = read_rows(path / "groups.tsv")
    if (answers != truth or [r["yes"] for r in details] != truth
            or int(query["queries"]) != len(truth) or int(query["repeats"]) != 5
            or sum(int(r["scans"]) for r in details) != int(query["scans"])
            or sum(int(r["scans"]) for r in groups) != int(query["scans"])
            or sum(int(r["queries"]) for r in groups) != len(truth)
            or len(groups) != 9):
        raise ValueError(f"answer or accounting mismatch: {path}")
    config = digest(fit_path / "radii.tsv")
    actual_identity = saved["identity"]
    expected_identity = {k: row[k] for k in ("graph", "method", "position", "pair")}
    expected_identity.update(query=hashes["benchmark"], graph_sha256=hashes["graph_sha256"],
                             config=config)
    if actual_identity != expected_identity or fitted["identity"]["inputs"] != hashes:
        raise ValueError(f"input identity mismatch: {path}")
    size = int(query["index_bytes"])
    base_size = int(fit_row["index_bytes"])
    fixed = row["method"] == "frontier-fixed"
    if (not fixed and (size != base_size or saved["table_sha256"] != fitted["table_sha256"])
            or fixed and size < base_size
            or not fixed and size > BUDGET * row["nodes"]):
        raise ValueError(f"fit or budget mismatch: {path}")
    build = float(fit_row["build_s"])
    mean = int(query["batch_ns"]) / len(truth) / 1000
    return dict(**row, graph_sha256=hashes["graph_sha256"], query_sha256=hashes["benchmark"],
                config_sha256=config, table_sha256=saved["table_sha256"],
                fit_receipt_sha256=digest(fit_path / "receipt.json"),
                query_receipt_sha256=digest(path / "receipt.json"),
                answers_sha256=saved["files"]["answers.tsv"],
                queries=len(truth), mismatches=0, build_s=build,
                mean_us=mean, batch_ns=int(query["batch_ns"]), index_bytes=size,
                fit_index_bytes=base_size, build_peak_kib=int((fit_path / "peak_kib.txt").read_text()),
                query_peak_kib=int((path / "peak_kib.txt").read_text()),
                ready_kib=int(query["ready_rss_kib"]), restore_s=float(query["setup_s"]),
                scans=int(query["scans"]), jumps=int(query.get("jumps", 0)),
                frontier_probes=int(query.get("frontier_probes", 0)),
                frontier_enqueued=int(query.get("frontier_enqueued", 0)),
                fallbacks=int(query.get("fallbacks", 0)),
                cost_1m_s=build+mean if not fixed else "NA",
                cost_1b_s=build+1000*mean if not fixed else "NA")


def summarize(rows):
    result = []
    references = (("frontier-off", "adaptive-demand", "mean_us"),
                  ("frontier-fixed", "frontier-off", "mean_us"),
                  ("frontier-budget", "adaptive-demand", "mean_us"),
                  ("frontier-budget", "adaptive-demand", "cost_1m_s"),
                  ("frontier-budget", "adaptive-demand", "cost_1b_s"))
    by_key = {(r["graph"], r["pair"], r["method"]): r for r in rows}
    for graph in dict.fromkeys(r["graph"] for r in rows):
        for method, reference, metric in references:
            deltas = []
            for pair in range(1, PAIRS+1):
                a = by_key[graph, pair, method][metric]
                b = by_key[graph, pair, reference][metric]
                deltas.append(100*(b-a)/b)
            result.append(dict(graph=graph, method=method, reference=reference, metric=metric,
                               median_pct=statistics.median(deltas), min_pct=min(deltas),
                               max_pct=max(deltas), wins=sum(d>0 for d in deltas)))
    return result


def run(output, graphs, cpu, memory):
    os.sched_setaffinity(0, {cpu})
    os.environ["KHOP_QUERY_REPEATS"] = "5"
    demand_profile.MEMORY = memory
    binary, compiler_inputs = compile_measurement()
    sources = {g: graph_inputs(g) for g in graphs}
    protocol = dict(graphs=graphs, methods=list(METHODS), pairs=PAIRS, repeats=5, warmup=1,
                    budget_bpv=BUDGET, threads=1, cpu=cpu, memory_gib=memory,
                    host=platform.node(), kernel=platform.release(),
                    commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                    binary_sha256=digest(binary), compiler_inputs=compiler_inputs,
                    driver_sha256=digest(Path(__file__)), inputs={g:s[3] for g,s in sources.items()})
    if (output / "protocol.json").exists():
        if json.loads((output / "protocol.json").read_text()) != protocol:
            raise ValueError("protocol changed; use a fresh output directory")
    else:
        json_file(output / "protocol.json", protocol)
    rows = []
    for graph, source in sources.items():
        work, edges, nodes, hashes = source
        truth, _ = query_split(source)
        for pair in range(1, PAIRS+1):
            block = output / "runs" / graph / f"pair-{pair}"
            base = block / "fit-adaptive-demand"
            budget = block / "fit-frontier-budget"
            # Fit each deployment once. Fixed modes share the baseline radii.
            fitted = set()
            for position, method in enumerate(block_order(METHODS, pair), 1):
                fit_dir = budget if method == "frontier-budget" else base
                fit_method = "frontier-budget" if fit_dir == budget else "adaptive-demand"
                if fit_method not in fitted:
                    fit(binary, fit_dir, graph, source, fit_method, BUDGET)
                    fitted.add(fit_method)
                dest = block / method
                config = fit_dir / "radii.tsv"
                identity = dict(graph=graph, method=method, position=position, pair=pair,
                                query=hashes["benchmark"], config=digest(config),
                                graph_sha256=hashes["graph_sha256"])
                checked_process(binary, dest, ["measure-eval", method, str(nodes), edges,
                                work / "benchmark.tsv", None, config, str(BUDGET*nodes), "-1", "trace"],
                                identity, FILES)
                rows.append(read_deployment(dict(graph=graph, pair=pair, method=method,
                            position=position, nodes=nodes, fit_path=str(fit_dir.relative_to(ROOT)),
                            query_path=str(dest.relative_to(ROOT))), truth, hashes))
        save_rows(output / "main.tsv", rows)
        save_rows(output / "comparison.tsv", summarize(rows))
        print(f"{graph}: {PAIRS*len(METHODS)} verified deployments", flush=True)


def verify(output):
    protocol = json.loads((output / "protocol.json").read_text())
    public = read_rows(output / "main.tsv")
    keys = {(r["graph"], int(r["pair"]), r["method"]) for r in public}
    required = {(g,p,m) for g in protocol["graphs"] for p in range(1, PAIRS+1) for m in METHODS}
    if keys != required or len(public) != len(required):
        raise ValueError("incomplete or duplicate coverage")
    inputs = {}
    for graph in protocol["graphs"]:
        work = ROOT / "dataset/workloads" / graph
        hashes = protocol["inputs"][graph]
        for split in ("train", "validation", "benchmark"):
            if digest(work / f"{split}.tsv") != hashes[split]:
                raise ValueError(f"input changed: {graph}/{split}")
        truth, _ = query_split((work, None, None, None))
        inputs[graph] = truth, hashes
    actual = []
    for record in public:
        row = {k:record[k] for k in ("graph", "method", "fit_path", "query_path")}
        row.update({k:int(record[k]) for k in ("pair", "position", "nodes")})
        if block_order(METHODS, row["pair"])[row["position"]-1] != row["method"]:
            raise ValueError("invalid deployment order")
        measured = read_deployment(row, *inputs[row["graph"]])
        if {k:str(v) for k,v in measured.items()} != record:
            raise ValueError("public row differs from raw measurements")
        actual.append(measured)
    if [{k:str(v) for k,v in r.items()} for r in summarize(actual)] != read_rows(output / "comparison.tsv"):
        raise ValueError("public comparison differs from measurements")
    print(f"Verified {len(actual)} deployments and {sum(r['queries'] for r in actual)} answers")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stage", choices=("pilot", "full"), default="pilot")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--memory-gib", type=int, default=48)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    out = args.output.resolve()
    if args.verify:
        verify(out)
    else:
        graphs = list(PILOT) if args.stage == "pilot" else [r["graph"] for r in
                 sorted(read_rows(ROOT / "dataset/graph_stats.tsv"), key=lambda r:int(r["edges"]))]
        out.mkdir(parents=True, exist_ok=True)
        with (out / ".run.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run(out, graphs, args.cpu, args.memory_gib)
