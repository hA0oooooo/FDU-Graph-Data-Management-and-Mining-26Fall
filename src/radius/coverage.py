"""Complete the paired four-byte radius experiment on every frozen directed graph."""
import argparse
import fcntl
import json
import os
from pathlib import Path

from radius_benchmark import (CPU, MEMORY, METHODS, OUTPUT as BENCHMARK, PAIRS, PRIOR, ROOT,
                              block_order, compile_measurement, digest, fit, graph_inputs,
                              json_file, measure, read_rows, save_rows)

OUTPUT = ROOT / "output/adaptive-radius/coverage"
BUDGET = 4
FIELDS = (
    "method", "pair", "position", "queries", "mismatches", "build_s", "mean_us", "batch_ns",
    "index_bytes", "candidates", "training_s", "probe_s", "choose_s", "validation_s", "encode_s",
    "probe_scans", "scans", "certified_true", "build_peak_kib", "query_peak_kib", "restore_s",
    "config_sha256", "candidate_sha256", "table_sha256", "details_sha256",
)


def previous_runs():
    recent = {}
    for row in read_rows(BENCHMARK / "main.tsv"):
        if (row["session"], row["budget_bpv"], row["split"]) == ("main", str(BUDGET), "benchmark") and row["method"] in METHODS:
            recent.setdefault(row["graph"], []).append(row)
    previous = {}
    for row in read_rows(PRIOR / "main.tsv"):
        if row["load"] == "mixed" and row["graph"] not in recent and row["method"] in METHODS:
            row["raw_path"] = str((PRIOR / "deploy/mixed" / row["graph"] / row["method"] /
                                  f"pair-{row['pair']}/query").relative_to(ROOT))
            previous.setdefault(row["graph"], []).append(row)
    return {**{g: (BENCHMARK, rows) for g, rows in recent.items()},
            **{g: (PRIOR, rows) for g, rows in previous.items()}}


def query_split(source):
    work, _, _, _ = source
    splits = [read_rows(work / f"{name}.tsv") for name in ("train", "validation", "benchmark")]
    src = [{int(r["s"]) for r in rows} for rows in splits]
    if any(src[i] & src[j] for i, j in ((0, 1), (0, 2), (1, 2))):
        raise ValueError(f"overlapping training, validation or benchmark sources in {work.name}")
    truth = [str(int(0 <= int(q["d"]) <= int(q["k"]))) for q in splits[-1]]
    return truth, [len(s) for s in src]


def collect(graph, source, origin, rows, truth, source_counts):
    _, _, n, hashes = source
    keys = {(r["method"], int(r["pair"])) for r in rows}
    required = {(m, p) for m in METHODS for p in range(1, PAIRS + 1)}
    if keys != required or len(rows) != len(required):
        raise ValueError(f"incomplete or duplicate deployments on {graph}")
    out = []
    for r in rows:
        path = ROOT / r["raw_path"]
        receipt = json.loads((path / "receipt.json").read_text())
        answers = path / "answers.tsv"
        if not (r["graph_sha256"] == hashes["graph_sha256"] and r["query_sha256"] == hashes["benchmark"]
                and receipt["files"]["answers.tsv"] == digest(answers)
                and receipt["files"]["details.tsv"] == r["details_sha256"] == digest(path / "details.tsv")
                and receipt["table_sha256"] == r["table_sha256"]
                and receipt["identity"]["config"] == r["config_sha256"]
                and int(r["mismatches"]) == 0 and int(r["queries"]) == len(truth)
                and [record["yes"] for record in read_rows(answers)] == truth
                and int(r["index_bytes"]) <= BUDGET * n):
            raise ValueError(f"measurement or input identity mismatch on {path}")
        out.append(dict(graph=graph, provenance=origin.name, nodes=n, budget_bpv=BUDGET,
                        threads=1, memory_gib=MEMORY, warmup=1, timed_batches=5,
                        **{key: r[key] for key in FIELDS}, ready_kib=r.get("ready_kib", "NA"),
                        train_sources=source_counts[0], validation_sources=source_counts[1],
                        benchmark_sources=source_counts[2], train_sha256=hashes["train"],
                        validation_sha256=hashes["validation"], graph_sha256=hashes["graph_sha256"],
                        query_sha256=hashes["benchmark"], answers_sha256=receipt["files"]["answers.tsv"],
                        query_receipt_sha256=digest(path / "receipt.json"), raw_path=r["raw_path"]))
    return out


def run(output):
    os.sched_setaffinity(0, {CPU})
    os.environ["KHOP_QUERY_REPEATS"] = "5"
    binary, cpp_inputs = compile_measurement()
    reused = previous_runs()
    graphs = sorted(read_rows(ROOT / "dataset/graph_stats.tsv"), key=lambda r: int(r["edges"]))
    inputs = {g["graph"]: graph_inputs(g["graph"]) for g in graphs}
    protocol = dict(graph_inputs={g: s[3] for g, s in inputs.items()}, bytes_per_vertex=BUDGET,
                    methods=list(METHODS), pairs=PAIRS, threads=1, memory_gib=MEMORY, cpu=CPU,
                    warmup=1, repeats=5, binary_sha256=digest(binary), cpp_inputs=cpp_inputs,
                    drivers={p: digest(Path(__file__).with_name(p)) for p in
                             ("coverage.py", "radius_benchmark.py", "demand_profile.py", "hotspot.py", "run.py")},
                    reused={g: str(folder.relative_to(ROOT) / "main.tsv") for g, (folder, _) in reused.items()})
    json_file(output / "protocol.json", protocol)
    combined = []
    for graph, source in inputs.items():
        truth, counts = query_split(source)
        if graph in reused:
            origin, rows = reused[graph]
        else:
            origin, rows = output, []
            for pair in range(1, PAIRS + 1):
                for position, method in enumerate(block_order(METHODS, pair), 1):
                    common = dict(session="coverage", graph=graph, budget_bpv=BUDGET,
                                  method=method, pair=pair, split="benchmark")
                    dest = output / "runs" / graph / method / f"pair-{pair}"
                    built = fit(binary, dest / "fit", graph, source, method, BUDGET)
                    row, _ = measure(binary, dest / "query", method, source, source[0] / "benchmark.tsv",
                                     dest / "fit", built, common)
                    rows.append(dict(**row, position=position))
        combined.extend(collect(graph, source, origin, rows, truth, counts))
        save_rows(output / "main.tsv", combined)
        print(f"{graph}: {len(rows)} verified deployments, source={origin.name}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(output)
