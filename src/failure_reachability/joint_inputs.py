"""Freeze a new, degree-stratified panel, excluding both construction panels."""
from array import array
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import random
from statistics import median

from construct_inputs import ARCHIVE as PREVIOUS, BASE, HERE, digest

WORK=Path("cache/failure-reachability/joint")
ARCHIVE=BASE/"joint"


def select(g):
    x=json.loads((PREVIOUS/"sources.json").read_text())[g]
    y=json.loads((PREVIOUS/"holdout/sources.json").read_text())[g]
    edges=Path("dataset/prepared")/(g+".edges")
    assert digest(edges)==x["sha256"]
    degree=array("I",[0])*x["nodes"]
    with edges.open("rb") as f:
        for line in f:
            u,v=line.split()
            if u!=v:
                degree[int(u)]+=1
    excluded=sorted(set(x["excluded"]+x["ids"]+y["ids"]))
    for u in excluded:
        degree[u]=0
    mid=median(d for d in degree if d)
    rng=random.Random(61501)
    sample=[rng.sample(array("I",(v for v,d in enumerate(degree) if d and (d>mid)==high)),4)
            for high in (False,True)]
    ids=[v for pair in zip(*sample) for v in pair]
    return dict(nodes=x["nodes"],sha256=x["sha256"],median=mid,excluded=excluded,
                ids=ids,degrees=[degree[v] for v in ids])


if __name__=="__main__":
    WORK.mkdir(exist_ok=True,parents=True)
    graphs=sorted(json.loads((PREVIOUS/"sources.json").read_text()))
    with ProcessPoolExecutor(4) as pool:
        panel=dict(zip(graphs,pool.map(select,graphs)))
    data=json.dumps(panel,indent=2)+"\n"
    if (ARCHIVE/"sources.json").exists():
        assert (ARCHIVE/"sources.json").read_text()==data
    (WORK/"sources.json").write_text(data)
    for g,x in panel.items():
        print(g,x["ids"])
