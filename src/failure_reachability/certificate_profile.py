"""Verify per-source certificate length and four layout sizes from the shortest-path DAG."""
import argparse
import io
import csv
import json
from pathlib import Path
import subprocess

from inline_build import BASE, CASES, HERE, write
from review_eval import FLAGS, MEMORY, ROOT, digest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu",type=int,required=True)
    args=parser.parse_args()
    work=ROOT/BASE/"inline/profile"
    out=ROOT/"output/failure-reachability/inline"
    work.mkdir(parents=True,exist_ok=True)
    out.mkdir(parents=True,exist_ok=True)
    binary=work/"profile"
    subprocess.run(["g++",*FLAGS,HERE/"certificate_profile.cpp","-o",binary],check=True,cwd=ROOT)
    command=["taskset","-c",str(args.cpu),"prlimit",f"--as={MEMORY}","--",binary]
    check=subprocess.check_output([*command,"--check"],text=True,cwd=ROOT).strip()
    inputs={}
    rows=[]
    for case,(graph,location) in CASES.items():
        edges=ROOT/"dataset/prepared"/(graph+".edges")
        if graph not in inputs:
            meta=json.loads((ROOT/f"dataset/frozen/{graph}.json").read_text())
            if digest(edges)!=meta["edges_sha256"]:
                raise ValueError(f"frozen edge digest mismatch on {graph}")
            inputs[graph]=dict(edges_sha256=meta["edges_sha256"],nodes=meta["nodes"],cohorts={})
        sources=ROOT/BASE/location/"sources.txt"
        text=subprocess.check_output([*command,str(inputs[graph]["nodes"]),edges,sources],
                                     cwd=ROOT,text=True)
        group=list(csv.DictReader(io.StringIO(text),delimiter="\t"))
        if [r["source"] for r in group]!=sources.read_text().split():
            raise ValueError(f"source list mismatch on {case}")
        rows.extend(dict(graph=graph,cohort=case,**r) for r in group)
        inputs[graph]["cohorts"][case]=digest(sources)
    result=out/"profile.tsv"
    write(result,rows)
    files=[HERE/f for f in ("certificate_profile.cpp","certificate_profile.py","inline_build.py",
                            "inline_records.hpp","rank.hpp","compact.hpp","algorithm.hpp")]
    files.extend([HERE/"review_eval.py",Path("src/benchmark/graph.hpp")])
    receipt=dict(check=check,cap=6,runs_per_source=3,cpu=args.cpu,memory_B=MEMORY,flags=FLAGS,
                 graphs=inputs,source_groups=len(CASES),source_rows=len(rows),
                 target_rows_checked=sum(int(r["targets_checked"]) for r in rows),
                 per_source_layout_sizes_checked=4*len(rows),
                 measured_bytes="retained row and source ID plus allocated row vector capacities",
                 timing="predict call only, shared loaded CSR, includes scratch allocation; nanoseconds",
                 files={str(p):digest(ROOT/p) for p in files},binary_sha256=digest(binary),
                 table_sha256=digest(result))
    (out/"profile.json").write_text(json.dumps(receipt,indent=2)+"\n")


if __name__=="__main__":
    main()
