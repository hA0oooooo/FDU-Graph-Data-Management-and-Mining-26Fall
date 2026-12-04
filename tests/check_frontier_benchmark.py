"""Check published frontier tables, optionally including machine-local receipts."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/radius"))
from frontier_benchmark import (BUDGET, METHODS, PAIRS, PILOT, block_order,
                                digest, query_split, read_rows, summarize, verify)


def public_tables(output):
    protocol = json.loads((output / "protocol.json").read_text())
    catalogue = read_rows(ROOT / "dataset/graph_stats.tsv")
    graphs = protocol["graphs"]
    assert graphs == list(PILOT) or set(graphs) == {r["graph"] for r in catalogue}
    assert len(graphs) == len(set(graphs))
    assert protocol["methods"] == list(METHODS)
    assert (protocol["pairs"], protocol["warmup"], protocol["repeats"],
            protocol["threads"], protocol["budget_bpv"]) == (PAIRS, 1, 5, 1, BUDGET)
    inputs = {}
    for graph in graphs:
        work = ROOT / "dataset/workloads" / graph
        source = json.loads((work / "manifest.json").read_text())
        benchmark = json.loads((work / "benchmark.json").read_text())
        hashes = protocol["inputs"][graph]
        assert hashes["graph_sha256"] == source["graph_sha256"] == benchmark["graph_sha256"]
        for split in ("train", "validation", "benchmark"):
            frozen = benchmark if split == "benchmark" else source
            assert digest(work / f"{split}.tsv") == hashes[split] == frozen["splits"][split]["sha256"]
        truth, _ = query_split((work, None, None, None))
        inputs[graph] = source["nodes"], len(truth), hashes
    rows = read_rows(output / "main.tsv")
    expected = {(g,p,m) for g in graphs for p in range(1, PAIRS+1) for m in METHODS}
    for row in rows:
        for key in ("pair", "position", "nodes", "queries", "mismatches", "batch_ns", "index_bytes",
                    "fit_index_bytes", "jumps", "frontier_probes", "frontier_enqueued"):
            row[key] = int(row[key])
        for key in ("build_s", "mean_us", "cost_1m_s", "cost_1b_s"):
            if row[key] != "NA":
                row[key] = float(row[key])
        graph, pair, method = row["graph"], row["pair"], row["method"]
        expected.remove((graph, pair, method))
        nodes, queries, hashes = inputs[graph]
        assert row["nodes"] == nodes and row["queries"] == queries and row["mismatches"] == 0
        assert row["graph_sha256"] == hashes["graph_sha256"] and row["query_sha256"] == hashes["benchmark"]
        assert row["position"] == 1 + block_order(METHODS, pair).index(method)
        mean = row["batch_ns"] / queries / 1000
        assert row["mean_us"] == mean and row["frontier_enqueued"] <= row["frontier_probes"]
        if method == "frontier-fixed":
            assert row["index_bytes"] >= row["fit_index_bytes"]
            assert row["cost_1m_s"] == row["cost_1b_s"] == "NA"
        else:
            assert row["index_bytes"] == row["fit_index_bytes"] <= nodes*BUDGET
            assert row["cost_1m_s"] == row["build_s"] + mean
            assert row["cost_1b_s"] == row["build_s"] + 1000*mean
    assert not expected
    assert [{key: str(value) for key,value in r.items()} for r in summarize(rows)] == read_rows(output / "comparison.tsv")
    print(f"Verified public tables for {len(graphs)} graphs and {len(rows)} deployments")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--receipts", action="store_true")
    args = parser.parse_args()
    public_tables(args.output)
    if args.receipts:
        verify(args.output)
