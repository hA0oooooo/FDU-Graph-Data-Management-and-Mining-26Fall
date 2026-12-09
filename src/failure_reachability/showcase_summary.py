"""Publish small, path-free tables from the verified Direct-Rank experiment receipts."""

import argparse
import csv
from hashlib import file_digest
import json
from pathlib import Path
from statistics import median

from break_even import INDEXED, check_timings, measure_input
from review_eval import ROOT

DEFAULT = Path("cache/failure-reachability/showcase")
PRIOR = Path("cache/failure-reachability/break-even/curves")
CROSS_GRAPHS = {"web-BerkStan", "soc-Pokec", "wiki-Talk", "soc-LiveJournal1"}


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f, delimiter="\t"))


def write(path, records):
    with path.open("w") as f:
        writer = csv.DictWriter(f, fieldnames=records[0].keys(), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def sha(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def final_prefixes(path, indexes=None):
    rows = [r for r in read(path) if indexes is None or r["method"] in indexes]
    selected = {}
    for row in rows:
        key = row["graph"], row["group"], row["profile"], row["phase"], row["method"]
        current = selected.get(key)
        if current is None or int(row["queries"]) > int(current["queries"]):
            selected[key] = row
    columns = ("graph", "group", "profile", "phase", "method", "queries", "build_ns",
               "query_ns", "query_ns_per_request", "total_ns", "index_bytes",
               "workspace_bytes", "peak_kib")
    return [{col: r[col] for col in columns} for _, r in sorted(selected.items())]


def indexed_effects(directory, graph, profile, detail, cohort):
    workload = ("natural-flow/natural-unique.tsv" if profile == "natural"
                else "pressure-input-exact.tsv")
    workload = directory / workload
    timing = directory / f"{profile}.tsv"
    if (sha(workload) != detail["input_sha256"] or sha(timing) != detail["timings_sha256"]
            or timing.with_suffix(".tsv.failures").exists()):
        raise ValueError(f"{graph}/{profile}: input or timing fingerprint mismatch")
    stats = measure_input(workload, graph, 1, profile)
    last = stats[-1]
    q = detail["queries"]
    if (last["distinct"] != q or last["queries"] != q or last["flip"] != detail["flips"]
            or last["requests_sha256"] != detail["request_sha256"]
            or last["answers_sha256"] != detail["answer_sha256"]):
        raise ValueError(f"{graph}/{profile}: verification metadata mismatch")
    check_timings(timing, [r["queries"] for r in stats], 5, INDEXED, True)
    build = {method: {} for method in INDEXED}
    total = {method: {} for method in INDEXED}
    hot = {method: [] for method in INDEXED}
    for r in read(timing):
        if int(r["queries"]) != q:
            continue
        method, round_no, build_ns, query_ns = (
            r["method"], int(r["round"]), int(r["build_ns"]), int(r["query_ns"])
        )
        if r["phase"] == "cold":
            build[method][round_no] = build_ns
            total[method][round_no] = build_ns + query_ns
        else:
            hot[method].append(query_ns / q)

    direct = "direct-rank"
    alternatives = [method for method in INDEXED if method != direct]
    fastest = min(alternatives, key=lambda method: median(total[method].values()))
    fastest_build = min(alternatives, key=lambda method: median(build[method].values()))
    fastest_hot = min(alternatives, key=lambda method: median(hot[method]))
    return dict(
        graph=graph, cohort=cohort, profile=profile, queries=q, flips=detail["flips"],
        direct_build_ms=round(median(build[direct].values()) / 1e6, 3),
        fastest_alternative_build=fastest_build,
        paired_build_speedup=round(median(build[fastest_build][i] / build[direct][i]
                                          for i in range(5)), 3),
        fastest_alternative_total=fastest,
        paired_total_speedup=round(median(total[fastest][i] / total[direct][i]
                                          for i in range(5)), 3),
        direct_total_leading_rounds=sum(
            all(total[direct][i] < total[m][i] for m in alternatives) for i in range(5)
        ),
        direct_hot_ns=round(median(hot[direct]), 3),
        fastest_alternative_hot=fastest_hot,
        fastest_alternative_hot_ns=round(median(hot[fastest_hot]), 3),
    )


def cross_tables(cross):
    verifier = json.loads((cross / "verification.json").read_text())
    if any(sha(cross / name) != expected for name, expected in verifier["sha256"].items()):
        raise ValueError("sealed cross-graph summary fingerprint mismatch")
    coverage = read(cross / "coverage.tsv")
    if ({(r["graph"], r["profile"]) for r in coverage}
            != {(g, p) for g in CROSS_GRAPHS for p in ("natural", "flip-50")}
            or len(coverage) != verifier["expected_cells"]
            or sum(r["status"] == "verified" for r in coverage) != verifier["verified_cells"]):
        raise ValueError("incomplete cross-graph coverage")
    scopes = [(r, cross / r["graph"] / "group-1", "random-holdout") for r in coverage]
    scopes.append(({"graph": "wiki-Talk", "profile": "flip-50"},
                   cross / "wiki-active-support/wiki-Talk/group-1", "wiki-active-support"))
    inputs, statuses, effects = [cross / "coverage.tsv", cross / "verification.json"], [], []
    for row, directory, cohort in scopes:
        graph, profile = row["graph"], row["profile"]
        receipt = directory / "receipt.json"
        data = json.loads(receipt.read_text())
        detail = data["profiles"][profile]
        if cohort == "random-holdout":
            if sha(receipt) != row["receipt_sha256"] or detail["status"] != row["status"]:
                raise ValueError(f"{graph}/{profile}: receipt fingerprint mismatch")
            if any(int(row[k]) != detail.get(k, 0) for k in ("queries", "flips")):
                raise ValueError(f"{graph}/{profile}: receipt counts mismatch")
        inputs.append(receipt)
        if detail["status"] == "verified":
            effects.append(indexed_effects(directory, graph, profile, detail, cohort))
        elif (cohort, graph, profile, detail["status"]) != (
                "random-holdout", "wiki-Talk", "flip-50", "unsupported-no-matched-queries"):
            raise ValueError(f"{graph}/{profile}: timing missing")
        statuses.append(dict(graph=graph, cohort=cohort, profile=profile,
                             sources=len(data["sources"]), status=detail["status"],
                             queries=detail.get("queries", 0), flips=detail.get("flips", 0)))
    return statuses, effects, inputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT)
    parser.add_argument("--previous", type=Path, default=PRIOR)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    directory = ROOT / args.input
    prior = ROOT / args.previous
    out = ROOT / args.output

    coverage, effects, cross_inputs = cross_tables(directory / "cross")
    paired = json.loads((directory / "faults/paired/coverage.json").read_text())
    variable = json.loads((directory / "variable-records/verdict.json").read_text())
    reproduction = json.loads((directory / "reproduce/prefix-receipt.json").read_text())
    if not paired["complete"] or paired["expected"] != paired["verified"]:
        raise ValueError("effective-fault experiment is incomplete")
    if variable["gate_passed"] or not all(row["verified"] for row in reproduction):
        raise ValueError("layout decision or frozen reproduction does not match the evidence")

    sources = [
        (prior / "summary.tsv", "prior-three-graphs"),
        (directory / "cross/summary.tsv", "four-additional-graphs"),
        (directory / "cross/wiki-active-support/summary.tsv", "wiki-active-sensitivity"),
    ]
    tables = {
        "indexed.tsv": [dict(protocol=name, **r) for path, name in sources
                        for r in final_prefixes(path, INDEXED)],
        "cross-coverage.tsv": coverage,
        "cross-effects.tsv": effects,
        "effective-faults.tsv": final_prefixes(directory / "faults/paired/summary.tsv"),
    }
    kept = {
        "effective-support.tsv": "faults/paired/matching.tsv",
        "workspace-control.tsv": "fresh-build/summary.tsv",
        "fault-lookup.tsv": "fair-lookup/summary.tsv",
        "horizon.tsv": "horizon/summary.tsv",
        "index-reload.tsv": "reload/summary.tsv",
        "variable-records.tsv": "variable-records/confirmation.tsv",
    }
    tables.update({name: read(directory / path) for name, path in kept.items()})
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write(out / name, rows)
    inputs = [p for p, _ in sources] + cross_inputs + [directory / name for name in (
        "faults/paired/summary.tsv", "faults/paired/coverage.json", "faults/reproduced/receipt.json",
        "reproduce/prefix-receipt.json", "variable-records/verdict.json", *kept.values()
    )]
    manifest = {
        "frozen_base": (directory / "base-commit.txt").read_text().strip(),
        "measurement": "Within graph and protocol; anchor source counts and profiles differ.",
        "source_sha256": {p.relative_to(ROOT).as_posix(): sha(p) for p in inputs},
        "tables_sha256": {name: sha(out / name) for name in tables},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")


if __name__ == "__main__":
    main()
