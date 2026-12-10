"""Compare the three resident layouts on Pokec's frozen four-source independent pressure workload."""
import argparse
from pathlib import Path
from statistics import median
import subprocess

from inline_eval import CASES, RESULTS, WORK, key, launch, read_json, save, write
from review_eval import FLAGS, HERE, MEMORY, digest, records


def inputs(restored):
    case="soc-Pokec-1"
    graph,group=CASES[case]
    frozen=WORK/("restored" if restored else "evaluation")/case
    meta=read_json(RESULTS/"layout-inputs.json")["cases"][case]
    graph_meta=read_json(Path(f"dataset/frozen/{graph}.json"))
    edges=Path(f"dataset/prepared/{graph}.edges")
    sources=(frozen if restored else group)/"sources.txt"
    warm,pressure=frozen/"warm.tsv",frozen/"holdout-flip-50.tsv"
    assert digest(edges)==meta["graph_sha256"]==graph_meta["edges_sha256"]
    assert digest(sources)==meta["sources_sha256"] and digest(warm)==meta["warm_sha256"]
    assert digest(pressure)==meta["profiles"]["holdout-flip-50"]["sha256"]
    warm_keys={key(r) for r in records(warm)}
    requests=records(pressure)
    pressure_keys={key(r) for r in requests}
    assert warm_keys.isdisjoint(pressure_keys) and len(pressure_keys)==len(requests)
    return graph,graph_meta["nodes"],edges,sources,warm,pressure,warm_keys,requests,pressure_keys


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu",type=int,required=True)
    parser.add_argument("--restored",action="store_true",help="use hash-checked public reconstructed inputs")
    parser.add_argument("--work",type=Path,default=WORK/"peer")
    parser.add_argument("--out",type=Path,default=RESULTS)
    args=parser.parse_args()
    graph,nodes,edges,sources,warm,pressure,warm_keys,requests,pressure_keys=inputs(args.restored)
    base=args.work
    base.mkdir(parents=True,exist_ok=True)
    binary=base/"control"
    source=HERE/"peer_lookup.cpp"
    subprocess.run(["g++",*FLAGS,source,"-o",binary],check=True)
    equivalent,rounds=base/"native.tsv",base/"rounds.tsv"
    launch(args.cpu,[binary,str(nodes),edges,sources,warm,pressure,equivalent,rounds])
    verify=records(equivalent)
    runs=records(rounds)
    methods=("direct-fixed","direct-inline","subtree-native")
    assert {r["source"] for r in verify}==set(sources.read_text().split())
    assert len(runs)==15 and {(int(r["round"]),r["method"]) for r in runs}=={
        (i,m) for i in range(5) for m in methods}
    summary=[]
    for m in methods:
        selected=[r for r in runs if r["method"]==m]
        size,={int(r["index_B"]) for r in selected}
        row=dict(method=m,index_B=size)
        for name,stat in (("min",min),("median",median),("max",max)):
            row["build_"+name+"_ms"]=round(stat(int(r["build_ns"])/1e6 for r in selected),3)
            for stage in ("first","hot"):
                row[stage+"_"+name+"_ns_per_query"]=round(stat(
                    int(r[stage+"_ns"])/int(r[stage+"_queries"]) for r in selected),3)
        summary.append(row)
    for r in summary:
        for stage in ("first","hot"):
            axis=stage+"_median_ns_per_query"
            r[stage+"_space_frontier"]=int(not any(
                p["index_B"]<=r["index_B"] and p[axis]<=r[axis]
                and (p["index_B"]<r["index_B"] or p[axis]<r[axis]) for p in summary))
    tables={"peer.tsv":summary,"peer-rounds.tsv":runs,"peer-equivalence.tsv":verify}
    args.out.mkdir(parents=True,exist_ok=True)
    for name,rows in tables.items(): write(args.out/name,rows)
    files=[HERE/f for f in ("peer_lookup.cpp","peer_lookup.py","inline_eval.py","review_eval.py",
              "replacement_layout.hpp","inline_records.hpp","rank.hpp","compact.hpp","algorithm.hpp")]
    files+=[Path("src/baselines/failure")/p for p in ("subtree.hpp","replacement.hpp")]
    files.append(Path("src/benchmark/graph.hpp"))
    save(args.out/"peer.json",dict(graph=graph,graph_sha256=digest(edges),source_sha256=digest(sources),
         warm_sha256=digest(warm),pressure_sha256=digest(pressure),warm=len(warm_keys),
         unique_pressure=len(pressure_keys),flips=sum(int(r["original"])<=int(r["k"])<int(r["deleted"])
            for r in requests),sources=len(verify),cap=6,rounds=5,cpu=args.cpu,memory_B=MEMORY,
         timed_methods=methods,native_content_checked=("subtree-repair","ssrp-separator","dso-near-tail"),
         equality="all rank IDs, parent, incoming, first and six replacement distances, retained capacities; all canonical intervals matched Direct-Rank",
         clock="single-process monotonic wall clock, warmed input CSR, distinct warm-up then one unseen pass and at least a million replayed visits",
         size="source IDs, row objects including domain fields, and allocated index vector capacities; shared CSR excluded",
         files={str(p):digest(p) for p in files},binary_sha256=digest(binary),flags=FLAGS,
         measurement_runner_sha256=digest(HERE/"peer_lookup.py"),
         table_sha256={name:digest(args.out/name) for name in tables}))


if __name__=="__main__":
    main()
