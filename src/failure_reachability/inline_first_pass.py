"""Measure a native index on one pass of previously unseen queries after disjoint warm-up."""
import argparse
from itertools import product
from pathlib import Path
from statistics import median
import subprocess

from inline_eval import CASES, PRIMARY, RESULTS, WORK, key, launch, read_json, save, write
from review_eval import FLAGS, HERE, digest, records


def run_case(case, cpu, dest):
    graph, group = CASES[case]
    frozen = WORK / "evaluation" / case
    inputs = read_json(frozen / "input.json")
    sources = group / "sources.txt"
    edges = Path(f"dataset/prepared/{graph}.edges")
    nodes = read_json(Path(f"dataset/frozen/{graph}.json"))["nodes"]
    profiles = ("holdout-natural", "holdout-flip-50")
    paths = [frozen / (p + ".tsv") for p in ("warm", *profiles)]
    hashes = [inputs["warm_sha256"]] + [inputs["profiles"][p]["sha256"] for p in profiles]
    assert [digest(p) for p in paths] == hashes and digest(edges) == inputs["graph_sha256"]
    assert digest(sources) == inputs["sources_sha256"]
    keys = [{key(r) for r in records(p)} for p in paths]
    assert all(keys[i].isdisjoint(keys[j]) for i, j in ((0, 1), (0, 2), (1, 2)))
    raw = dest / (case + ".tsv")
    launch(cpu, [dest/"first-pass", str(nodes), edges, sources, *paths, raw])
    rows = records(raw)
    expect = set(product(("natural", "pressure"), range(5), ("fixed", "native")))
    indexed = {(r["profile"], int(r["round"]), r["method"]): r for r in rows}
    assert set(indexed) == expect and len(rows) == len(expect)
    summary = []
    for profile in ("natural", "pressure"):
        selected = [r for r in rows if r["profile"] == profile]
        count, = {int(r["queries"]) for r in selected}
        latencies = {m: [int(indexed[profile, i, m]["query_ns"]) / count for i in range(5)]
                     for m in ("native", "fixed")}
        ratios = [n / f for n, f in zip(latencies["native"], latencies["fixed"])]
        summary.append(dict(cohort=case, profile=profile, queries=count, warm=len(records(paths[0])),
                            fixed_ns=round(median(latencies["fixed"]), 3),
                            native_ns=round(median(latencies["native"]), 3),
                            paired_ratio=round(median(ratios), 4), paired_min=round(min(ratios), 4),
                            paired_max=round(max(ratios), 4)))
    receipt = dict(case=case, cpu=cpu, graph_sha256=inputs["graph_sha256"],
                   sources_sha256=inputs["sources_sha256"], input_sha256=hashes,
                   rows_sha256=digest(raw))
    return summary, [dict(cohort=case, **r) for r in rows], receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--work", type=Path, default=WORK/"first-pass-run")
    args = parser.parse_args()
    args.work.mkdir(parents=True)
    source = HERE/"inline_first_pass.cpp"
    binary = args.work/"first-pass"
    subprocess.run(["g++", *FLAGS, source, "-o", binary], check=True)
    result = [run_case(case, args.cpu, args.work) for case in PRIMARY]
    RESULTS.mkdir(exist_ok=True, parents=True)
    write(RESULTS/"native-first-pass.tsv", [r for summary, _, _ in result for r in summary])
    write(RESULTS/"native-first-pass-rounds.tsv", [r for _, rounds, _ in result for r in rounds])
    save(RESULTS/"native-first-pass.json", dict(binary_sha256=digest(binary), flags=FLAGS,
         source_sha256={p.name:digest(p) for p in (source, HERE/"inline_first_pass.py", HERE/"inline_records.hpp",
          HERE/"rank.hpp", HERE/"compact.hpp", HERE/"algorithm.hpp")},
         cases=[r for _, _, r in result], table_sha256={p:digest(RESULTS/p) for p in
         ("native-first-pass.tsv", "native-first-pass-rounds.tsv")}))


if __name__ == "__main__":
    main()
