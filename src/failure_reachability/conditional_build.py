"""Measure conditional construction costs on structurally selected, unseen small balls."""
import argparse
from array import array
from itertools import accumulate
import json
from pathlib import Path
import random
from statistics import median

import bounded_build as bench

GRAPHS = ("web-Google","web-BerkStan","cit-Patents")
BANDS = ("1-32","33-256")
SEED = 512431


def sample(graph,spec,excluded):
    path=Path(f"dataset/prepared/{graph}.edges")
    if bench.digest(path)!=spec["edges_sha256"]:
        raise ValueError("unexpected canonical graph "+graph)
    degrees=array("I",[0])*spec["nodes"]
    neighbors=array("I")
    previous=0
    with path.open("rb") as f:
        for line in f:
            u,v=map(int,line.split())
            if u<previous:
                raise ValueError("expected canonical tail-sorted arcs")
            previous=u
            degrees[u]+=1
            neighbors.append(v)
    offsets=array("I",[0])
    offsets.extend(accumulate(degrees))
    def size(source):
        reached={source}
        frontier=[source]
        arcs=0
        for _ in range(6):
            next_level=[]
            for u in frontier:
                arcs+=degrees[u]
                if arcs>256:
                    return arcs
                for i in range(offsets[u],offsets[u+1]):
                    v=neighbors[i]
                    if v not in reached:
                        next_level.append(v)
                        reached.add(v)
            frontier=next_level
            if not frontier:
                break
        return arcs
    rng=random.Random(SEED)
    seen=set(excluded)
    considered=0
    hits={band:0 for band in BANDS}
    selected=[]
    while considered<20000 and len(seen)<spec["nodes"] and len(selected)<6:
        v=rng.randrange(spec["nodes"])
        if v in seen:
            continue
        seen.add(v)
        if not degrees[v]:
            continue
        considered+=1
        arcs=size(v)
        if arcs>256:
            continue
        band=BANDS[int(arcs>32)]
        hits[band]+=1
        if hits[band]<=3:
            selected.append(dict(source=v,cohort="new",degree=degrees[v],layer=band,
                                 named_case=False,ball_arcs=arcs,draw=considered))
    return dict(stage="confirmation",nodes=spec["nodes"],edges_sha256=spec["edges_sha256"],
                inspected_positive=considered,qualifying_by_band=hits,selected=selected)


def freeze(out,primary):
    old=json.loads(bench.HISTORY.read_text())["graphs"]
    book={k:primary[k] for k in ("source_sha256","byte_limit","gate")}
    book.update(seed=SEED, max_inspected_positive=20000, quota_per_band=3, query_seed=512421,
                prior_inputs_sha256=bench.digest(out/"inputs.json"), conditional_script_sha256=bench.digest(Path(__file__)),
                prior_history_sha256=bench.digest(bench.HISTORY), graphs={})
    for g in GRAPHS:
        excluded=set(old[g]["exclusions"]) | {r["source"] for r in old[g]["selected"]+primary["graphs"][g]["selected"]}
        book["graphs"][g]=sample(g,primary["graphs"][g],excluded)
    with (out/"conditional-inputs.json").open("x") as f:
        json.dump(book,f,indent=2)
        f.write("\n")


def aggregate(book,raw):
    # Reuse the per-source paired calculation, not the unconditional promotion decision.
    timed,_=bench.summarize(book,raw)
    candidate=[r for r in timed if r["method"]=="candidate"]
    expected={(g,s["source"]):s["ball_arcs"] for g,graph in book["graphs"].items() for s in graph["selected"]}
    if any(not r["local"] or int(r["probe_arcs"])!=expected[r["graph"],r["source"]] for r in candidate):
        raise ValueError("eligibility and measured route disagree")
    groups=[]
    for graph in GRAPHS:
        for band in (*BANDS,"all"):
            ratios=[r["median_build_ratio"] for r in candidate if r["graph"]==graph and (band=="all" or r["layer"]==band)]
            groups.append(dict(graph=graph,band=band,sources=len(ratios),minimum=min(ratios) if ratios else "",
                median=median(ratios) if ratios else "",maximum=max(ratios) if ratios else ""))
    return timed,groups


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("freeze","run","verify"))
    parser.add_argument("--out",type=Path,default=bench.OUT)
    parser.add_argument("--work",type=Path,default=bench.WORK/"conditional")
    parser.add_argument("--cpus",nargs="+",type=int,default=[8,9,10])
    a=parser.parse_args()
    out=a.out
    primary=json.loads((out/"inputs.json").read_text())
    if a.action=="freeze":
        freeze(out,primary)
        return
    book=json.loads((out/"conditional-inputs.json").read_text())
    if (book["prior_inputs_sha256"]!=bench.digest(out/"inputs.json") or book["prior_history_sha256"]!=bench.digest(bench.HISTORY)
            or book["conditional_script_sha256"]!=bench.digest(Path(__file__))):
        raise ValueError("conditional protocol identity changed")
    if a.action=="run":
        bench.commands(book,a.work,a.cpus)
        binary=bench.digest(a.work/"bench")
        if binary!=json.loads((out/"verification.json").read_text())["binary_sha256"]:
            raise ValueError("compiled benchmark differs from primary executable")
        raw=[]
        queries={}
        for g,spec in book["graphs"].items():
            folder=a.work/g
            raw.extend(dict(graph=g,**r) for r in bench.rows(folder/"measurements.tsv"))
            queries[g]={str(s["source"]):bench.digest(folder/f"{s['source']}.tsv") for s in spec["selected"]}
        bench.table(out/"conditional-rounds.tsv",raw)
        bench.save(out/"conditional-verification.json",dict(binary_sha256=binary,
                   frozen_inputs_sha256=bench.digest(out/"conditional-inputs.json"),oracle_stream_sha256=queries))
    raw=bench.rows(out/"conditional-rounds.tsv")
    timed,summary=aggregate(book,raw)
    for label,rows in (("sources",timed),("summary",summary)):
        path=out/f"conditional-{label}.tsv"
        if a.action=="run":
            bench.table(path,rows)
        elif [{k:str(v) for k,v in r.items()} for r in rows]!=bench.rows(path):
            raise ValueError("conditional result differs from original rounds")
    for row in summary:
        print(row)

if __name__=="__main__":
    main()
