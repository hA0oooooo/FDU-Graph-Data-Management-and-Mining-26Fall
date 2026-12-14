"""Select disjoint, degree-stratified sources before inspecting any timings."""
from array import array
from concurrent.futures import ProcessPoolExecutor
from hashlib import file_digest
import json
from pathlib import Path
import random
from statistics import median

BASE = Path("output/failure-reachability")
WORK = Path("cache/failure-reachability/construct")
HERE = Path("src/failure_reachability")
ARCHIVE = BASE / "construct"


def digest(path):
    with open(path, "rb") as f:
        return file_digest(f, "sha256").hexdigest()


def sample(graph):
    a = json.loads((BASE / "threshold/sources.json").read_text())[graph]
    b = json.loads((BASE / "adaptive/inputs.json").read_text())["graphs"][graph]
    edges = Path("dataset/prepared") / (graph + ".edges")
    assert digest(edges) == a["sha256"] == b["sha256"]
    excluded = set(a["excluded"]) | set(b["excluded"])
    excluded.update(item["source"] for panel in (a,b) for item in panel["selected"])
    if graph == "wiki-Talk":
        excluded.update([45938,784915])
    degree = array("I", [0]) * a["nodes"]
    with edges.open("rb") as f:
        for line in f:
            u,v = line.split()
            if u != v:
                degree[int(u)] += 1
    for v in excluded:
        degree[v] = 0
    mid = median(x for x in degree if x)
    rng = random.Random(61439)
    pools = [array("I",(v for v,d in enumerate(degree) if d and (d>mid)==high))
             for high in (False,True)]
    ids = [v for pair in zip(*(rng.sample(pool,4) for pool in pools)) for v in pair]
    return dict(nodes=a["nodes"],sha256=a["sha256"],excluded=sorted(excluded),median=mid,
                strata=list(map(len,pools)),ids=ids,degrees=[degree[v] for v in ids])


if __name__ == "__main__":
    WORK.mkdir(exist_ok=True, parents=True)
    names = sorted(json.loads((BASE / "threshold/sources.json").read_text()))
    with ProcessPoolExecutor(4) as pool:
        inputs = dict(zip(names,pool.map(sample,names)))
    data = json.dumps(inputs,indent=2) + "\n"
    (WORK / "sources.json").write_text(data)
    if (ARCHIVE / "sources.json").exists():
        assert (ARCHIVE / "sources.json").read_text() == data
    for graph,info in inputs.items():
        print(graph,info["ids"],info["degrees"])
