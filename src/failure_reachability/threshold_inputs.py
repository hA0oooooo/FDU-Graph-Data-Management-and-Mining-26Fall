"""Freeze the unused-source strata before any performance measurements."""
import csv
import json
import random
import statistics
from array import array
from pathlib import Path
from review_eval import digest

OUT = Path("output/failure-reachability")
WORK = Path("cache/failure-reachability/threshold")
GRAPHS = sorted(f.stem for f in Path("dataset/frozen").glob("*.json"))
SEED = 61403


def excluded(graph):
    with open(f"dataset/workloads/{graph}/benchmark-uniform.tsv") as f:
        ids = {int(x["s"]) for x in csv.DictReader(f,delimiter="\t")}
    for file in ("selection/inputs","bounded-build/inputs","bounded-build/conditional-inputs"):
        g=json.loads((OUT/(file+".json")).read_text())["graphs"].get(graph,{})
        ids.update(g.get("exclusions",[]))
        ids.update(x["source"] for x in g.get("selected",[]))
    for case in json.loads((OUT/"inline/layout-inputs.json").read_text())["cases"].values():
        if case["graph"]==graph:
            ids.update(case["recipe"]["source_ids"])
    return ids


def sample(graph):
    info=json.loads(Path(f"dataset/frozen/{graph}.json").read_text())
    edges=Path(f"dataset/prepared/{graph}.edges")
    assert digest(edges)==info["edges_sha256"]
    degree=array("I",[0])*info["nodes"]
    with edges.open("rb") as f:
        for line in f:
            u,v=line.split()
            if u!=v:
                degree[int(u)]+=1
    old=excluded(graph)
    for u in old:
        degree[u]=0
    mid=statistics.median(x for x in degree if x)
    rng=random.Random(SEED)
    chosen=[]
    for high in (False,True):
        pool=array("I",(v for v,x in enumerate(degree) if x and (x>mid)==high))
        chosen.extend(dict(source=v,degree=degree[v],layer="high" if high else "low")
                      for v in rng.sample(pool,min(len(pool),4)))
    return dict(nodes=info["nodes"],sha256=info["edges_sha256"],excluded=sorted(old),
                median=mid,selected=chosen)


if __name__=="__main__":
    from concurrent.futures import ProcessPoolExecutor
    WORK.mkdir(parents=True,exist_ok=True)
    with ProcessPoolExecutor(7) as pool:
        manifest=dict(zip(GRAPHS,pool.map(sample,GRAPHS)))
    (WORK/"sources.json").write_text(json.dumps(manifest,indent=2)+"\n")
