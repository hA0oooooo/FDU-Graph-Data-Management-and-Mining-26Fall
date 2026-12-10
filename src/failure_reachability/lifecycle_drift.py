"""Check a stale index and an index rebuilt after a permanent edge deletion."""
import argparse
import json
from pathlib import Path
import subprocess

from lifecycle import GRAPHS, PARENT, frozen_inputs, save
from review_eval import ROOT, digest, records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", required=True, type=int)
    parser.add_argument("--work", type=Path, default=Path("cache/failure-reachability/inline/lifecycle-drift"))
    parser.add_argument("--out", type=Path, default=Path("output/failure-reachability/inline"))
    args = parser.parse_args()
    work, output = ROOT/args.work, ROOT/args.out
    work.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).with_suffix(".cpp")
    binary = work/"lifecycle-drift"
    flags = ["-O3", "-std=c++20", "-Wall", "-Wextra", "-Werror"]
    subprocess.run(["g++", *flags, source, "-o", binary], check=True)
    result, inputs = [], {}
    for graph in GRAPHS:
        graph_args, sources, expected, *_ = frozen_inputs(graph)
        requests = PARENT/graph/"group-1/flip-50-requests.tsv"
        raw = work/(graph+".tsv")
        with raw.open("w") as out:
            subprocess.run(["taskset", "-c", str(args.cpu), binary, *graph_args, sources, requests],
                           check=True, stdout=out)
        rows = records(raw)
        if [r["selection"] for r in rows] != ["uniform","training-max-flips"]:
            raise ValueError("missing deletion control")
        for row in rows:
            counts = {k:int(v) for k,v in row.items() if k != "selection"}
            if (counts["training"]+counts["held_out"]+counts["excluded_same_edge"] != len(expected)
                or counts["held_out"] != counts["old_yes"]+counts["old_no"] or counts["stale_no"] != 0
                or counts["unresolved"] != counts["unresolved_yes"]+counts["unresolved_no"]
                or counts["old_yes"] != counts["extra_no"]+counts["unresolved"]
                or counts["stale_yes"] != counts["extra_no"]+counts["unresolved_no"]):
                raise ValueError("held-out accounting mismatch")
            result.append(dict(graph=graph, **row))
        inputs[graph] = dict(graph=digest(graph_args[1]), sources=digest(sources), requests=digest(requests), raw=digest(raw))
    table = output/"lifecycle-drift.tsv"
    save(table,result)
    deps = ["lifecycle_drift.cpp","lifecycle_drift.py","lifecycle.py","rank.hpp","compact.hpp","algorithm.hpp","../benchmark/graph.hpp"]
    proof = dict(selection="one uniform edge per graph (seed 218411), and training-max flips (smaller edge ID wins ties)",
        split="FNV-1a on little-endian uint32 source,target,k; hold out bit 32; group all candidate failures together",
        verification="original answers checked with exact BFS and Direct-Rank; remove canonical arc, remap surviving failed IDs, compare rebuilt Direct-Rank with new exact BFS; verify singleton negative certificates per request",
        counterexample="length-two diamond: both singleton failures answer yes, deleting both answers no; checked by exact search and both indices",
        compiler=subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(), flags=flags,
        binary_sha256=digest(binary), code_sha256={f:digest(source.parent/f) for f in deps},
        graph_inputs_sha256=inputs, table_sha256=digest(table))
    (output/"lifecycle-drift-verification.json").write_text(json.dumps(proof,indent=2)+"\n")


if __name__ == "__main__":
    main()
