"""Single-source replication on disjoint roots for the two fixed operators."""
import argparse
from array import array
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import csv
import gzip
import json
import math
from pathlib import Path
from queue import Empty, Queue
import random
import statistics as st
import subprocess
import time

from construct_inputs import ARCHIVE, WORK, HERE, digest
from construct_run import BENCH, FIELDS, METHODS
from construct_summary import table, fixed

CACHE=WORK/"holdout"
CHILD=ARCHIVE/"holdout"
ARMS=["direct","fused","inplace","push","repair"]
TESTS=[("inplace","direct"),("inplace","fused"),("push","repair")]


def select(pair):
    g,x=pair
    edges=Path("dataset/prepared")/(g+".edges")
    assert digest(edges)==x["sha256"]
    degree=array("I",[0])*x["nodes"]
    with edges.open("rb") as f:
        for line in f:
            u,v=line.split()
            if u!=v:
                degree[int(u)]+=1
    for u in x["excluded"]+x["ids"]:
        degree[u]=0
    mid=st.median(i for i in degree if i)
    rng=random.Random(61463)
    samples=[rng.sample(array("I",(v for v,d in enumerate(degree) if d and (d>mid)==hi)),4)
             for hi in (False,True)]
    ids=[u for pair in zip(*samples) for u in pair]
    return dict(median=mid,ids=ids,degrees=[degree[u] for u in ids])


def rounds(g,s):
    order=[METHODS.index(m) for m in ARMS]
    random.Random(f"61463/{g}/{s}").shuffle(order)
    for r in range(-1,5):
        yield r,order
        order=order[1:]+order[:1]


def measure(cores,until):
    assert len(set(cores))==len(cores) and 1<=len(cores)<=12
    parent=json.loads((ARCHIVE/"sources.json").read_text())
    CACHE.mkdir(exist_ok=True)
    with ProcessPoolExecutor(4) as pool:
        panel=dict(zip(parent,pool.map(select,parent.items())))
    (CACHE/"sources.json").write_text(json.dumps(panel,indent=2)+"\n")
    conf=dict(seed=61463,workers=len(cores),binary=digest(BENCH),
              inputs=digest(CACHE/"sources.json"),parent=digest(ARCHIVE/"sources.json"),
              script=digest(HERE/"construct_holdout.py"))
    if (CACHE/"protocol.json").exists():
        assert conf==json.loads((CACHE/"protocol.json").read_text())
    (CACHE/"protocol.json").write_text(json.dumps(conf,indent=2)+"\n")
    jobs=Queue()
    for g in ("soc-LiveJournal1","soc-Pokec","wiki-Talk","cit-Patents","web-BerkStan","web-Google","email-Eu-core"):
        lanes={"soc-LiveJournal1":6,"soc-Pokec":4,"wiki-Talk":4}.get(g,1)
        for i in range(lanes):
            jobs.put((g,i,panel[g]["ids"][i::lanes]))
    def worker(core):
        while True:
            try:
                g,i,ids=jobs.get_nowait()
            except Empty:
                return
            f=CACHE/f"{g}-{i}.tsv"
            if f.exists():
                continue
            tasks=[(s,r,order) for s in ids for r,order in rounds(g,s)]
            payload="".join(f"6 {r} {s} {''.join(map(str,order))}\n" for s,r,order in tasks)
            out=subprocess.run(["taskset","-c",str(core),"prlimit","--as=8589934592","--",BENCH,
                     str(parent[g]["nodes"]),f"dataset/prepared/{g}.edges"],input=payload,text=True,
                     stdout=subprocess.PIPE,check=True,timeout=until-time.time() if until else None)
            lines=iter(out.stdout.splitlines())
            rows=[]
            for s,r,order in tasks:
                for pos,m in enumerate(order):
                    line=next(lines)
                    assert line.split("\t")[0]==METHODS[m]
                    rows.append(f"{g}\t{s}\t6\t{r}\t{pos}\t"+line)
            assert next(lines,None) is None
            f.with_suffix(".part").write_text("\n".join(rows)+"\n")
            f.with_suffix(".part").replace(f)
            print(g,i,flush=True)
    with ThreadPoolExecutor(len(cores)) as pool:
        list(pool.map(worker,cores))


def analyse(panel,rows,parent):
    assert panel.keys()==parent.keys() and len(rows)==1680
    index={(r["graph"],int(r["ids"]),int(r["round"]),r["method"]):r for r in rows}
    assert len(index)==1680
    ratios=[]
    for g,x in panel.items():
        assert len(set(x["ids"]))==8 and not set(x["ids"]).intersection(parent[g]["ids"]+parent[g]["excluded"])
        assert [v>x["median"] for v in x["degrees"]]==[False,True]*4
        for s in x["ids"]:
            identity=set()
            for r,order in rounds(g,s):
                for pos,i in enumerate(order):
                    a=index[g,s,r,METHODS[i]]
                    assert int(a["order"])==pos and int(a["h"])==6 and int(a["ns"])>0
                    assert int(a["peak_kib"])<8*1024**2 and int(a["bytes"])>0
                    identity.add((a["fingerprint"],a["bytes"]))
                    if r==-1 and i==0:
                        assert int(a["path"])!=int(a["other"]) and max(int(a["path"]),int(a["other"]))<2**32-1
            assert len(identity)==1
            assert index[g,s,-1,"direct"]["scans"]==index[g,s,-1,"inplace"]["scans"]
    result=[]
    for cand,ref in TESTS+[("push","direct"),("push","fused"),("push","inplace")]:
        by_graph=[]
        blocks=[]
        wins=stable=0
        for g,x in panel.items():
            log=[]
            for s in x["ids"]:
                observed=[int(index[g,s,r,ref]["ns"])/int(index[g,s,r,cand]["ns"]) for r in range(5)]
                ratio=st.median(observed)
                wins+=ratio>1
                stable+=min(observed)>1
                log.append(math.log(ratio))
                ratios.append(dict(graph=g,source=s,candidate=cand,reference=ref,ratio=fixed(ratio)))
            by_graph.append(st.mean(log))
            blocks.extend([log[::2],log[1::2]])
        rng=random.Random(61469)
        sample=sorted(sum(sum(rng.choices(a,k=4)) for a in blocks)/56 for _ in range(20000))
        low,high=math.exp(sample[99]),math.exp(sample[19899])
        mean=math.exp(st.mean(by_graph))
        leave=math.exp((sum(by_graph)-max(by_graph))/6)
        passed=mean>=1.05 and low>1 and wins>=29 and leave>1
        result.append(dict(candidate=cand,reference=ref,ratio=fixed(mean),lower99=fixed(low),
                           upper99=fixed(high),wins=wins,stable=stable,loo_min=fixed(leave),
                           criterion=("pass" if passed else "fail") if (cand,ref) in TESTS else "diagnostic"))
    return {"ratios.tsv":table(ratios),"comparisons.tsv":table(result)}


def collect(dest):
    conf=json.loads((CACHE/"protocol.json").read_text())
    panel=json.loads((CACHE/"sources.json").read_text())
    rows=[]
    for p in sorted(CACHE.glob("*.tsv")):
        with p.open() as f:
            rows.extend(csv.DictReader(f,fieldnames=FIELDS,delimiter="\t"))
    values=analyse(panel,rows,json.loads((ARCHIVE/"sources.json").read_text()))
    dest.mkdir(parents=True,exist_ok=True)
    (dest/"sources.json").write_bytes((CACHE/"sources.json").read_bytes())
    (dest/"rounds.tsv.gz").write_bytes(gzip.compress(table(rows).encode(),mtime=0))
    conf["raw"]=digest(dest/"rounds.tsv.gz")
    for path,content in values.items():
        (dest/path).write_text(content)
    (dest/"protocol.json").write_text(json.dumps(conf,indent=2)+"\n")


def verify(dest):
    meta=json.loads((dest/"protocol.json").read_text())
    assert meta["parent"]==digest(ARCHIVE/"sources.json") and meta["seed"]==61463
    assert meta["inputs"]==digest(dest/"sources.json") and meta["raw"]==digest(dest/"rounds.tsv.gz")
    assert meta["script"]==digest(HERE/"construct_holdout.py") and 1<=meta["workers"]<=12
    if dest==CHILD:
        assert meta["binary"]==json.loads((ARCHIVE/"protocol.json").read_text())["binary"]
    with gzip.open(dest/"rounds.tsv.gz","rt") as f:
        rows=list(csv.DictReader(f,delimiter="\t"))
    values=analyse(json.loads((dest/"sources.json").read_text()),rows,json.loads((ARCHIVE/"sources.json").read_text()))
    for path,content in values.items():
        assert content==(dest/path).read_text()
    print(values["comparisons.tsv"])


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["run","collect","verify"])
    p.add_argument("cores",nargs="*",type=int)
    p.add_argument("--until",type=int)
    p.add_argument("--folder",type=Path,default=CHILD)
    a=p.parse_args()
    if a.mode=="run":
        measure(a.cores,a.until)
    else:
        if a.mode=="collect":
            collect(a.folder)
        verify(a.folder)
