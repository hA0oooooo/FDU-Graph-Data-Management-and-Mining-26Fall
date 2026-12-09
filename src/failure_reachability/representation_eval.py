"""Compare interval and per-layer certificates and probe large-graph build costs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from pathlib import Path
import json
import os
import statistics
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from benchmark.common import ROOT, digest, inputs

CACHE = ROOT / "cache/failure-reachability"
FROZEN = CACHE / "review-validation/paired"
LEGACY = ROOT / "output/failure-reachability"
GRAPHS = ("email-Eu-core", "web-Google", "cit-Patents", "wiki-Talk", "soc-LiveJournal1")
FLAGS = ["-O3", "-std=c++20", "-Wall", "-Wextra", "-Werror"]


def run(command, **kwargs):
    return subprocess.run(command, cwd=ROOT, check=True, **kwargs)


def found(path):
    with path.open() as f:
        return list(csv.DictReader(f, delimiter="\t"))


def table(path, lines):
    with path.open("w") as handle:
        writer = csv.DictWriter(handle, fieldnames=lines[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(lines)


def experiment(graph, cpu, out, exe):
    _, edges, meta, _ = inputs(graph)
    entries = []
    receipt = []
    base = ["timeout", "-k", "5s", "240s", "taskset", "-c", str(cpu), "prlimit",
            "--as=8589934592", "--", exe, str(meta["nodes"]), edges]
    if graph in GRAPHS[:3]:
        frozen = FROZEN / graph
        protocol = json.loads((frozen / "receipt.json").read_text())
        for group in (1, 2):
            spec = protocol["groups"][group-1]
            source = frozen / f"sources-{group}.txt"
            streams = [frozen / f"workload-{group}" / f"{name}.tsv"
                       for name in ("natural-long", "flip-50", "repeated")]
            pairs = {path.name: digest(path) for path in streams}
            if digest(source) != spec["source_sha256"] or any(
                    spec["workload"][k] != v for k,v in pairs.items()):
                raise RuntimeError(f"{graph} input hash mismatch")
            target = out / f"{graph}-{group}.tsv"
            with target.open("w") as handle:
                run([*base, source, *streams], stdout=handle)
            data = found(target)
            for stream in streams:
                rows = [r for r in data if r["profile"]==stream.stem]
                if len(rows)!=5 or {r["round"] for r in rows}!={str(n) for n in range(5)}:
                    raise RuntimeError(f"{graph} incomplete representation comparison")
                normalized = lambda label: statistics.median(
                    int(r[label])/(int(r["queries"])*int(r["passes"])) for r in rows)
                entries.append(dict(graph=graph, group=group, profile=stream.stem,
                    queries=rows[0]["queries"], interval_ns=normalized("interval_ns"),
                    layer_ns=normalized("layer_ns"), **{k:rows[0][k] for k in (
                        "interval_bytes","layer_bytes","directory_bytes","interval_entries","layer_entries")},
                    interval_copy_ns=statistics.median(int(r["interval_copy_ns"]) for r in rows),
                    layer_encode_ns=statistics.median(int(r["layer_encode_ns"]) for r in rows)))
            receipt.append(dict(graph=graph, group=group, graph_sha256=meta["edges_sha256"],
                                source_sha256=digest(source), workload_sha256=pairs, cpu=cpu))
    else:
        legacy = LEGACY / graph / "uniform/protocol.json"
        protocol = json.loads(legacy.read_text())
        if protocol["graph_sha256"] != meta["edges_sha256"]:
            raise RuntimeError(f"{graph} historical graph hash differs")
        roots = protocol["roots"][:4 if graph=="soc-LiveJournal1" else 12]
        source = out / f"{graph}-sources.txt"
        source.write_text("".join(f"{s}\n" for s in roots))
        target = out / f"{graph}.tsv"
        with target.open("w") as handle:
            run([*base, source], stdout=handle)
        data = found(target)
        for count in (1,len(roots)):
            rows = [r for r in data if int(r["sources"])==count and r["round"]!="-1"]
            assert len(rows)==5
        receipt.append(dict(graph=graph, graph_sha256=meta["edges_sha256"],
                            source_sha256=digest(source), source_protocol_sha256=digest(legacy), cpu=cpu))
    print(graph,"verified",flush=True)
    return entries, receipt


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpus", type=int, nargs=5, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args=parser.parse_args()
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    exe=out/"representation"
    run(["g++", *FLAGS, HERE/"representation_eval.cpp","-o",exe])
    sources=[HERE/name for name in ("representation_eval.cpp","representation_eval.py","rank.hpp",
                                   "compact.hpp","algorithm.hpp")] + [HERE.parent/"benchmark/graph.hpp"]
    protocol=dict(base=run(["git","rev-parse","HEAD"],capture_output=True,text=True).stdout.strip(),
                  source_sha256={p.name:digest(p) for p in sources}, binary_sha256=digest(exe),
                  flags=FLAGS, address_space_bytes=8589934592, threads_per_cell=1)
    results=[]
    with ThreadPoolExecutor(max_workers=len(GRAPHS)) as jobs:
        futures=[jobs.submit(experiment,g,cpu,out,exe) for g,cpu in zip(GRAPHS,args.cpus,strict=True)]
        for future in futures:
            results.append(future.result())
    table(out/"summary.tsv",[entry for entries,_ in results for entry in entries])
    protocol["groups"]=[entry for _,receipts in results for entry in receipts]
    (out/"receipt.json").write_text(json.dumps(protocol,indent=2)+"\n")


if __name__=="__main__":
    main()
