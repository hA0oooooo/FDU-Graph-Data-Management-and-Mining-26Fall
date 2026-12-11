"""Freeze unseen source cohorts before any construction timing."""
import argparse
from array import array
import csv
from hashlib import sha256
import json
from pathlib import Path
import random
from statistics import median_low

from review_eval import digest

DEVELOPMENT = ("email-Eu-core", "web-Google", "soc-Pokec")
CONFIRMATION = ("cit-Patents", "web-BerkStan", "wiki-Talk")
WORK = Path("cache/failure-reachability/selection")
OUT = Path("output/failure-reachability/selection")
BASE = Path("output/failure-reachability")
CACHE = Path("cache/failure-reachability")


def previous_sources(graph):
    seen = set()
    pools = 0
    for path in CACHE.rglob("*.txt"):
        if (WORK in path.parents or "source" not in path.name or
                not any(part == graph or part.startswith(graph+"-") for part in path.parts)):
            continue
        tokens = path.read_text(errors="replace").split()
        if tokens and all(x.isdecimal() for x in tokens):
            seen.update(map(int, tokens))
            pools += 1
    for path in (Path(f"dataset/workloads/{graph}/benchmark-uniform.tsv"),
                 BASE/"refinement/mechanism-inputs.tsv", BASE/"refinement/space-by-source.tsv",
                 BASE/"inline/profile.tsv"):
        with path.open() as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                if row.get("graph",graph)==graph:
                    src=row.get("source",row.get("s"))
                    if src and src.isdecimal():
                        seen.add(int(src))
    manifest=json.loads((BASE/"inline/layout-inputs.json").read_text())
    for spec in manifest["cases"].values():
        if spec["graph"]==graph:
            seen.update(spec["recipe"]["source_ids"])
    return sorted(seen), pools


def freeze(path):
    graphs={}
    for graph in DEVELOPMENT+CONFIRMATION:
        spec=json.loads(Path(f"dataset/frozen/{graph}.json").read_text())
        edges=Path(f"dataset/prepared/{graph}.edges")
        if digest(edges)!=spec["edges_sha256"]:
            raise ValueError(f"noncanonical graph: {graph}")
        degrees=array("I",[0])*spec["nodes"]
        with edges.open("rb") as f:
            for line in f:
                degrees[int(line.split(maxsplit=1)[0])]+=1
        excluded,pools=previous_sources(graph)
        omit=set(excluded)
        positive=[d for i,d in enumerate(degrees) if d and i not in omit]
        split=median_low(positive)
        layers={"low":[], "high":[], "zero":[]}
        for i,d in enumerate(degrees):
            if i not in omit:
                layers["zero" if not d else "low" if d<=split else "high"].append(i)
        rng=random.Random(427031)
        block=6 if graph in DEVELOPMENT else 4
        sample=[]
        for layer, candidates in layers.items():
            count=min(len(candidates), 1 if layer=="zero" else block)
            sample+= [dict(source=v,layer=layer,degree=degrees[v]) for v in rng.sample(candidates,count)]
        graphs[graph]=dict(nodes=spec["nodes"],edges_sha256=spec["edges_sha256"],median_degree=split,
                           tied_at_median=positive.count(split),available={k:len(v) for k,v in layers.items()},
                           exclusions=excluded,previous_pool_files=pools,selected=sample)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x") as f:
        json.dump(dict(head="b288d8c",plan_sha256=digest(Path("plan.md")), seed=427031,
                       workload_seeds=[427033,427037],staged_prefixes=[128,512,2048],
                       cores=8,memory_limit_B=8*1024**3,core_hours=24,wall_limit_hours=3,rounds=5,
                       metric="within-source paired median, within-graph geometric mean, arithmetic mean of graph ratios",
                       development=DEVELOPMENT,confirmation=CONFIRMATION,graphs=graphs),f,indent=2)
        f.write("\n")
    print(path, digest(path))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=OUT/"inputs.json")
    freeze(parser.parse_args().out)
