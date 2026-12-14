"""Freeze held-out source and failure streams without loading any timing results."""
from array import array
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import argparse
import csv
import json
import os
from pathlib import Path
import random
import statistics
import subprocess
import tempfile

from review_eval import FLAGS, digest
from threshold_inputs import GRAPHS, OUT, excluded

SEED = 71933
WORK = Path("cache/failure-reachability/adaptive")
DEST = OUT / "adaptive"
HERE = Path("src/failure_reachability")
PROFILES = ("sample", "paired", "shared", "drift", "warm")
HEADER = "source target k failed from to original deleted".split()


def json_file(name):
    return json.loads((OUT / f"{name}.json").read_text())


def historical(graph):
    prior = json_file("threshold/sources")[graph]
    old = excluded(graph) | set(prior["excluded"]) | {r["source"] for r in prior["selected"]}
    old.update(json_file("build-horizon/inputs")["cases"].get(graph, {}).get("sources", []))
    cohort = json_file("bounded-build/factorial-inputs")["graphs"].get(graph, {})
    old.update(item["source"] for item in cohort.get("sources", []))
    for stream in json_file("refinement/native-manifest")["streams"]:
        if stream["graph"] == graph:
            old.update(stream["sources"])
    return old


def select(graph):
    meta = json.loads(Path(f"dataset/frozen/{graph}.json").read_text())
    edges = Path(f"dataset/prepared/{graph}.edges")
    if digest(edges) != meta["edges_sha256"]:
        raise ValueError(f"graph hash changed: {graph}")
    old = historical(graph)
    degree = array("I", [0]) * meta["nodes"]
    with edges.open("rb") as f:
        for line in f:
            u, v = line.split()
            if u != v:
                degree[int(u)] += 1
    for u in old:
        degree[u] = 0
    median = statistics.median(x for x in degree if x)
    rng = random.Random(SEED)
    chosen = []
    populations = {}
    for layer in ("low", "high"):
        pool = array("I", (u for u, x in enumerate(degree) if x and (x > median) == (layer == "high")))
        populations[layer] = len(pool)
        chosen.extend(dict(source=v, degree=degree[v], layer=layer)
                      for v in rng.sample(pool, min(4, len(pool))))
    return dict(nodes=meta["nodes"], sha256=meta["edges_sha256"], excluded=sorted(old),
                median=median, populations=populations, selected=chosen)


def generate(graph, meta, binary):
    sources = [str(s["source"]) for s in meta["selected"]]
    output = subprocess.check_output([binary, str(meta["nodes"]), f"dataset/prepared/{graph}.edges",
                                      str(SEED), *sources], text=True)
    return output


def profiles(groups, source):
    sample, warm = groups["sample"], groups["warm"]
    paired = []
    rng = random.Random(SEED + source)
    for row in sample:
        d, r = row[-2:]
        if d < r <= 6:
            pair = [(*row[:2], k, *row[3:]) for k in (r-1,r)]
            rng.shuffle(pair)
            paired.extend(pair)
    first, second = groups["first"], groups["second"]
    shared = first if len(first) >= 2 else []
    drift = first * 3 + second * 3 if second else []
    return dict(sample=sample,paired=paired,shared=shared,drift=drift,warm=warm)


def check(source, ball, streams):
    warm = streams["warm"]
    sample = streams["sample"]
    targets = [r[1] for r in warm + sample]
    if (len(targets) != min(ball, 512) or len(set(targets)) != len(targets)
            or len(warm) != len(targets)//5 or source in targets):
        raise ValueError(f"{source}: invalid target sample")
    labels = {}
    formal = {r[1] for r in sample}
    for profile, records in streams.items():
        for s,t,k,e,u,v,d,r in records:
            if s != source or not (1 <= d <= 6 and d <= r <= 7 and 0 <= k <= 6):
                raise ValueError(f"{source}: invalid distance or threshold")
            if (profile != "warm") != (t in formal):
                raise ValueError(f"{source}: warm target overlap")
            if labels.setdefault((s,t,e),(u,v,d,r)) != (u,v,d,r):
                raise ValueError(f"{source}: conflicting labels")
    shared = streams["shared"]
    if shared and (len({r[3] for r in shared}) != 1 or len({r[1] for r in shared}) != len(shared)):
        raise ValueError(f"{source}: invalid shared sequence")
    drift = streams["drift"]
    if drift and (len({r[3] for r in drift}) != 2 or set(Counter(drift).values()) != {3}):
        raise ValueError(f"{source}: invalid drift sequence")


def write_graph(graph, meta, raw, root):
    balls, grouped = {}, defaultdict(lambda: defaultdict(list))
    for line in raw.splitlines():
        kind, s, *rest = line.split("\t")
        s = int(s)
        if kind == "ball":
            balls[s] = int(rest[0])
        else:
            grouped[s][kind].append((s,*map(int,rest)))
    support = []
    for item in meta["selected"]:
        s = item["source"]
        folder = root / graph / str(s)
        folder.mkdir(parents=True, exist_ok=True)
        streams = profiles(grouped[s], s)
        check(s, balls[s], streams)
        item.update(reachable=balls[s],flows={})
        for name, rows in streams.items():
            path = folder / f"{name}.tsv"
            with path.open("w") as f:
                writer = csv.writer(f,delimiter="\t",lineterminator="\n")
                writer.writerow(HEADER)
                writer.writerows(rows)
            item["flows"][name] = dict(rows=len(rows),sha256=digest(path))
            support.append(dict(graph=graph,source=s,layer=item["layer"],degree=item["degree"],
                                reachable=balls[s],sampled=min(balls[s],512),profile=name,rows=len(rows),
                                targets=len({r[1] for r in rows}),faults=len({r[3] for r in rows}),
                                triples=len({(r[1],r[3]) for r in rows}),unique=len(set(rows)),
                                positive=sum(r[-1]<=r[2] for r in rows),
                                flips=sum(r[-2]<=r[2]<r[-1] for r in rows),
                                unresolved=sum(d<k and d<r for _,_,k,_,_,_,d,r in rows),
                                detours=sum(d<r<=k for _,_,k,_,_,_,d,r in rows)))
    return support


def freeze(graphs, generated, binary, work, dest):
    dest.mkdir(exist_ok=True,parents=True)
    summary = []
    for graph in GRAPHS:
        summary.extend(write_graph(graph,graphs[graph],generated[graph],work/"flows"))
    with (dest / "support.tsv").open("w") as file:
        writer = csv.DictWriter(file,fieldnames=list(summary[0]),delimiter="\t",lineterminator="\n")
        writer.writeheader()
        writer.writerows(summary)
    sources = [HERE / f for f in ("adaptive_inputs.cpp","adaptive_inputs.py","threshold_inputs.py","review_eval.py")]
    sources.append(Path("src/benchmark/graph.hpp"))
    manifest = dict(seed=SEED,profiles=PROFILES,graphs=graphs,
                    compiler=subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(),
                    flags=FLAGS,code={str(p):digest(p) for p in sources},
                    binary_sha256=digest(binary),support_sha256=digest(dest/"support.tsv"),
                    previous_sha256=digest(OUT/"threshold/sources.json"))
    (dest/"inputs.json").write_text(json.dumps(manifest, indent=2)+"\n")


def prepare(graph):
    meta = select(graph)
    return graph, meta, generate(graph,meta,WORK/"generate")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true", help="write the initial frozen manifest")
    args = parser.parse_args()
    if args.freeze and (DEST/"inputs.json").exists():
        parser.error("adaptive inputs already frozen")
    WORK.mkdir(exist_ok=True,parents=True)
    binary = WORK / "generate"
    subprocess.run(["g++",*FLAGS,HERE/"adaptive_inputs.cpp","-o",binary],check=True)
    graphs, generated = {}, {}
    with ProcessPoolExecutor(min(7,len(os.sched_getaffinity(0)))) as pool:
        for graph, meta, raw in pool.map(prepare, GRAPHS):
            graphs[graph] = meta
            generated[graph] = raw
    with tempfile.TemporaryDirectory(dir=WORK) as temp:
        stage = Path(temp)
        freeze(graphs,generated,binary,stage,stage)
        if args.freeze:
            DEST.mkdir(parents=True,exist_ok=True)
            for name in ("support.tsv","inputs.json"):
                (stage/name).replace(DEST/name)
        elif (graphs != json_file("adaptive/inputs")["graphs"]
              or digest(DEST/"support.tsv") != digest(stage/"support.tsv")):
            raise ValueError("reconstructed streams or source strata differ")
        for path in (stage/"flows").glob("*/*/*.tsv"):
            target = WORK/path.relative_to(stage)
            target.parent.mkdir(exist_ok=True,parents=True)
            path.replace(target)
    print("all adaptive inputs match the frozen manifest")
