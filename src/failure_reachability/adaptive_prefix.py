"""Restart the same frozen executable at shorter old-source horizons."""
import argparse
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from statistics import median, geometric_mean
from collections import defaultdict
from adaptive_run import WORK, OUT, SRC, FIELDS, digest, records, old_flows, load

ARMS=["front-0","sparse","fix0-0","fix2-0","fix4-0","fix6-0","fix4-1"]
TAIL=["front-0","dag","guard"]
ROOT=WORK/"horizon"

def run(dest):
    ROOT.mkdir(exist_ok=True)
    exe=ROOT/"bench"
    dev=load(OUT/"development.json")
    for f,h in dev["code"].items():assert digest(SRC.parents[1]/f)==h
    subprocess.run(["g++",*dev["flags"],SRC/"adaptive_eval.cpp","-o",exe],check=True)
    data,jobs=old_flows()
    groups=defaultdict(list)
    for g,s,split,path,profiles in jobs:
        p=profiles[0]
        lines=(path/(p+".tsv")).read_text().splitlines(keepends=True)
        names=[]
        if split=="stress":
            for i in range(7):
                names.append(f"tail{i}")
                (path/(names[-1]+".tsv")).write_text("".join(lines))
        else:
            for n in (1,4,16,64,128):
                if n>=len(lines)-1:continue
                names.append(f"q{n}")
                (path/(names[-1]+".tsv")).write_text("".join(lines[:n+1]))
            names.append("sample")
        groups[g,split=="stress"].append(",".join([str(s),str(path),*names]))
    def worker(job):
        i,((g,tail),items)=job
        assert digest(SRC.parents[1]/f"dataset/prepared/{g}.edges")==data[g]["sha256"]
        cmd=["taskset","-c",str(40+i),"prlimit","--as=8589934592","--",exe,str(data[g]["nodes"]),
             f"dataset/prepared/{g}.edges",",".join(TAIL if tail else ARMS),"0" if tail else "5",*items]
        r=subprocess.check_output(cmd,text=True)
        return "".join(g+"\told\t"+line+"\n" for line in r.splitlines())
    with ThreadPoolExecutor(8) as pool:
        result="".join(pool.map(worker,enumerate(groups.items())))
    path=dest/"horizon.tsv"
    path.write_text(FIELDS.replace(" ","\t")+"\n"+result)
    spec=dict(binary=digest(exe),development=digest(OUT/"development.json"),
              code=digest(SRC/"adaptive_prefix.py"),data=digest(path),workers=8,limit_gib=8)
    (dest/"horizon.json").write_text(json.dumps(spec,indent=2)+"\n")

def verify(dest):
    spec=load(dest/"horizon.json")
    assert spec["data"]==digest(dest/"horizon.tsv") and spec["development"]==digest(OUT/"development.json")
    assert spec["code"]==digest(SRC/"adaptive_prefix.py")
    cells=defaultdict(dict)
    for row in records(dest/"horizon.tsv"):
        key=row["graph"],row["source"],row["profile"],row["method"]
        trial=int(row["round"])
        assert trial not in cells[key]
        cells[key][trial]=row
    expected=set()
    for x in load(OUT/"development.json")["streams"]:
        if x["profile"]=="warm":continue
        stress=x["profile"]=="wiki"
        names=[f"tail{i}" for i in range(7)] if stress else [
            "sample",*(f"q{n}" for n in (1,4,16,64,128) if n<x["n"])]
        for p in names:
            for m in TAIL if stress else ARMS:
                key=x["graph"],str(x["source"]),p,m
                expected.add(key)
                assert set(cells[key])==({-1} if stress else set(range(-1,5)))
                n=int(p[1:]) if p.startswith("q") else x["n"]
                assert all(int(z["n"])==n for z in cells[key].values())
    assert set(cells)==expected
    for profile in ("q1","q4","q16","q64","q128","sample"):
        keys=[(g,s) for g,s,p,m in sorted(cells) if p==profile and m=="front-0"]
        print(profile,len(keys),end=" ")
        for m in ARMS[1:]:
            ratios=[]
            for g,s in keys:
                def total(a,i):
                    z=cells[g,s,profile,a][i]
                    return int(z["build_ns"])+int(z["first_ns"])
                ratios.append(median(total(m,i)/total("front-0",i) for i in range(5)))
            print(m,round(geometric_mean(ratios),3),end=" ")
        print()
    for g,s,p,m in sorted(cells):
        if p=="tail0" and m=="front-0":
            v=[int(cells[g,s,f"tail{i}",m][-1]["p95_ns"])/int(cells[g,s,f"tail{i}","dag"][-1]["p95_ns"])
               for i in range(7)]
            print(s,"p95 ratios",min(v),median(v),max(v))

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["run","verify"])
    args=parser.parse_args()
    if args.action=="run":run(OUT)
    verify(OUT)
