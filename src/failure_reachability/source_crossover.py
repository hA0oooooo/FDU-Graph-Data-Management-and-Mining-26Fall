"""Measure build amortization for the largest distinct-demand source in each matched cohort."""
import argparse
import json
from collections import Counter
from pathlib import Path

from break_even import CHECKPOINTS, LIB, METHODS, capped, check_timings, measure_input, summarize
from review_eval import MEMORY, ROOT, digest, records, write_rows
from showcase_faults import request_id
from showcase_cross import write_requests

PARENT = Path("cache/failure-reachability/showcase/faults/paired")
GRAPHS = ("email-Eu-core", "web-Google")


def freeze(directory, graph):
    parent = PARENT/graph/"group-1"
    info = json.loads((parent/"flip-50.json").read_text())
    source_hash = json.loads((parent/"receipt.json").read_text())["source_sha256"]
    original = parent/"flip-50-requests.tsv"
    all_warm = parent/"warm-requests.tsv"
    if (info["status"] != "verified" or digest(original) != info["workload_sha256"]
            or digest(all_warm) != info["warm_sha256"] or digest(parent/"sources.txt") != source_hash):
        raise ValueError("input fingerprints disagree with matched cohort")
    rows = records(original)
    if len({request_id(r) for r in rows}) != len(rows):
        raise ValueError("matched requests have duplicates")
    counts = Counter(int(r["source"]) for r in rows)
    source = min(counts, key=lambda v: (-counts[v],v))
    selected = [r for r in rows if int(r["source"])==source]
    warm = [r for r in records(all_warm) if int(r["source"])==source]
    if not warm or {request_id(r)[:3] for r in selected} & {request_id(r)[:3] for r in warm}:
        raise ValueError("need disjoint positive-length per-source warm-up")
    destination = directory/graph/"group-1"
    destination.mkdir(parents=True)
    (destination/"sources.txt").write_text(f"{source}\n")
    write_requests(destination/"warm.tsv", warm)
    write_requests(destination/"requests.tsv",selected)
    graph_meta = json.loads(Path(f"dataset/frozen/{graph}.json").read_text())
    edges = Path(f"dataset/prepared/{graph}.edges")
    if digest(edges)!=graph_meta["edges_sha256"]:
        raise ValueError("wrong graph")
    prefixes = sorted({q for q in (100,250,500,1000,len(selected)) if q<=len(selected)})
    return dict(graph=graph, group=1, source=source, selection_counts=dict(sorted(counts.items())),
                prefixes=prefixes, requests=len(selected),
                flips=sum(int(r["original"])<=int(r["k"])<int(r["deleted"]) for r in selected),
                warm=len(warm), nodes=graph_meta["nodes"], edges=str(edges), graph_sha256=graph_meta["edges_sha256"],
                parent_requests_sha256=info["workload_sha256"], parent_warm_sha256=info["warm_sha256"],
                selected_sha256=digest(destination/"requests.tsv"), warm_sha256=digest(destination/"warm.tsv"))


def measure(directory, spec, cpu):
    graph = spec["graph"]
    root = directory/graph/"group-1"
    rows = records(root/"requests.tsv")
    final_rows, checks = [], []
    for q in spec["prefixes"]:
        input_file, result_file = root/f"input-{q}.tsv",root/f"timing-{q}.tsv"
        write_requests(input_file,rows[:q])
        oracle = measure_input(input_file,graph,1,"single-source")[-1]
        if oracle["queries"]!=oracle["distinct"] or oracle["queries"]!=q:
            raise ValueError("invalid single-source prefix")
        capped(cpu,[PARENT/"break-even",str(spec["nodes"]),spec["edges"],root/"sources.txt",input_file,
                    root/"warm.tsv",result_file,"5","all"],300)
        check_timings(result_file, sorted({n for n in CHECKPOINTS if n<q}|{q}),5,METHODS,True)
        if result_file.with_suffix(".tsv.failures").exists():
            raise ValueError("one or more method runs failed")
        final_rows.extend(r for r in records(result_file) if int(r["queries"])==q)
        checks.append(dict(graph=graph,source=spec["source"],queries=q,flips=oracle["flip"],
                           requests_sha256=oracle["requests_sha256"],answers_sha256=oracle["answers_sha256"],
                           timings_sha256=digest(result_file)))
    combined = root/"single-source.tsv"
    write_rows(combined,final_rows)
    return combined, checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu",required=True,type=int)
    parser.add_argument("--work",type=Path,default=Path("cache/failure-reachability/refinement/source-crossover"))
    parser.add_argument("--output",type=Path,default=Path("output/failure-reachability/refinement"))
    args = parser.parse_args()
    directory = ROOT/args.work
    directory.mkdir(parents=True)
    (directory/"measured_runner.py").write_bytes(Path(__file__).read_bytes())
    protocol = json.loads((PARENT/"protocol.json").read_text())
    if digest(PARENT/"break-even")!=protocol["binaries"]["break-even"] or digest(LIB)!=protocol["esti_sha256"]:
        raise ValueError("frozen benchmark binary or ESTI changed")
    cohorts = [freeze(directory, g) for g in GRAPHS]
    prereg = dict(selection="largest distinct request count in each original matched flip-50 group 1; tie broken by smallest numeric source ID; filter in original order",
                  cohorts=cohorts, binary_sha256=protocol["binaries"]["break-even"], esti_sha256=protocol["esti_sha256"],
                  parent_protocol_sha256=digest(PARENT/"protocol.json"), suite="all", rounds=5,
                  address_cap_bytes=MEMORY,threads=1,seed_condition="one historically frozen group per graph")
    (directory/"selection.json").write_text(json.dumps(prereg,indent=2)+"\n")
    files, checks = [], []
    for cohort in cohorts:
        file, receipt = measure(directory,cohort,args.cpu)
        files.append(file)
        checks.extend(receipt)
    summarize(files,directory)
    publish(directory, prereg, checks, args.output)


def publish(directory, prereg, checks, destination):
    lookup = {c["graph"]:c for c in prereg["cohorts"]}
    destination.mkdir(parents=True,exist_ok=True)
    outputs = {}
    for raw, name in (("envelope","source-crossover-curves"),("envelope-crossover","source-crossover"),
                      ("summary","source-crossover-methods")):
        table = [dict(**r,source=lookup[r["graph"]]["source"]) for r in records(directory/f"{raw}.tsv")]
        dest = destination/f"{name}.tsv"
        write_requests(dest,table)
        outputs[dest.name] = digest(dest)
    measured_script = directory/"measured_runner.py"
    evidence = dict(**prereg, runner_sha256=digest(measured_script), publisher_sha256=digest(Path(__file__)),
                    prefix_receipts=checks, tables_sha256=outputs)
    (destination/"source-crossover-verification.json").write_text(json.dumps(evidence,indent=2)+"\n")


if __name__ == "__main__":
    main()
