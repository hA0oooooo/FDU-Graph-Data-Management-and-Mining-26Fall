"""Assemble or independently recompute the threshold experiment."""
import csv
import json
import math
import random
import shutil
import sys
from collections import defaultdict,Counter
from statistics import median,geometric_mean as geo
from pathlib import Path
from threshold_inputs import GRAPHS,OUT,WORK,digest

BUILD="source h round method ns bytes peak_kib fingerprint reached terminal activations scans boundary tight repair"
CASE="source target k tail head edge d r warm keep"
TIME="source round method style replay n build_ns query_ns bytes peak_kib roots expanded scans hits internal_hits"
METHODS="direct snapshot subtree dag-bi reverse endpoint adaptive witness bi lru".split()
TYPES=["direct","fused","snapshot","subtree"]
BASE=OUT/"threshold"

def parse(file):
    with file.open() as f:
        for row in csv.DictReader(f,delimiter="\t"):
            yield {k:(int(v) if v.isdigit() or v=="-1" else v) for k,v in row.items()}

def write(path,rows,check):
    data="\t".join(rows[0])+"\n"+"".join("\t".join(map(str,r.values()))+"\n" for r in rows)
    if check:assert path.read_text()==data,path
    else:path.write_text(data)

def assemble(target):
    target.mkdir(exist_ok=True,parents=True)
    shutil.copy(WORK/"sources.json",target)
    for mode in ("build","query"):
        folder=WORK/(mode+"-runs")
        protocol=json.loads((folder/"protocol.json").read_text())
        streams={"B":("build",BUILD)} if mode=="build" else {"C":("cases",CASE),"T":("query",TIME)}
        lines={tag:["graph\t"+header.replace(" ","\t")+"\n"] for tag,(_,header) in streams.items()}
        for g,i,ids in protocol["tasks"]:
            with (folder/f"{g}-{i}.tsv").open() as f:
                for line in f:
                    tag,data=("B",line) if mode=="build" else line.split("\t",1)
                    assert len(data.split())==len(streams[tag][1].split())
                    lines[tag].append(g+"\t"+data)
        protocol["outputs"]={}
        for tag,(name,_) in streams.items():
            path=target/(name+".tsv")
            path.write_text("".join(lines[tag]))
            protocol["outputs"][path.name]=digest(path)
        (target/(mode+".json")).write_text(json.dumps(protocol,indent=2)+"\n")

def build(target,roots,check):
    blocks=defaultdict(dict)
    for x in parse(target/"build.tsv"):
        key=x["graph"],x["source"],x["h"]
        idx=x["round"],x["method"]
        assert idx not in blocks[key] and x["ns"]>0
        blocks[key][idx]=x
    assert set(blocks)=={(g,s,h) for g in GRAPHS for s in roots[g]+["batch"]
                         for h in ([6] if s=="batch" else [2,4,6])}
    result=[]
    ratios={}
    for (g,s,h),rows in sorted(blocks.items(),key=lambda x:str(x[0])):
        assert set(rows)=={(r,m) for r in range(-1,5) for m in TYPES}
        assert len({x["bytes"] for x in rows.values()})==1
        diags=[rows[-1,m] for m in TYPES]
        for field in "fingerprint reached terminal activations scans boundary".split():
            assert len({x[field] for x in diags})==1
        assert diags[0]["fingerprint"]
        values={m:median(rows[r,m]["ns"] for r in range(5)) for m in TYPES}
        info=dict(graph=g,source=s,h=h)
        info.update({m+"_ms":round(v/1e6,6) for m,v in values.items()})
        for m in TYPES[1:]:
            ratio=median(rows[r,m]["ns"]/rows[r,"direct"]["ns"] for r in range(5))
            info[m+"_over_direct"]=round(ratio,6)
            ratios[g,s,h,m]=ratio
        info.update({k:diags[1][k] for k in "reached terminal activations scans boundary tight repair".split()})
        result.append(info)
    write(target/"construction.tsv",result,check)
    summary=[]
    for h in (6,4,2,0):
        for m in TYPES[1:]:
            group={g:[ratios[g,s,h or 6,m] for s in (roots[g] if h else ["batch"])] for g in GRAPHS}
            means={g:geo(v) for g,v in group.items()}
            summary.append(dict(h=h or "batch6",method=m,wins=sum(x>1 for v in group.values() for x in v),
                                equal_graph=round(geo(means.values()),6),**{g:round(x,6) for g,x in means.items()}))
            if h!=6:continue
            rng=random.Random(61403)
            strata=[list(map(math.log,v[i:i+4])) for v in group.values() for i in (0,4)]
            draws=sorted(math.exp(sum(sum(rng.choices(v,k=4)) for v in strata)/56) for _ in range(10000))
            loo={g:geo(y for k,y in means.items() if k!=g) for g in GRAPHS}
            print(m,"bounds",draws[249],draws[9749],"omit one",min(loo.values()),max(loo.values()))
            stats=dict(lower=draws[249],upper=draws[9749],omit=loo)
            path=target/f"uncertainty-{m}.json"
            if check:
                def close(x,y):return math.isclose(x,y,rel_tol=1e-10)
                prev=json.loads(path.read_text())
                assert all(close(stats[k],prev[k]) for k in ("lower","upper"))
                assert all(close(loo[g],prev["omit"][g]) for g in GRAPHS)
            else:path.write_text(json.dumps(stats,indent=2)+"\n")
    write(target/"ratios.tsv",summary,check)

def classify(x):
    d,r=x["d"],x["r"]
    return "same" if r==d else "lost" if r==7 else "one" if r==d+1 else "long"

def queries(target,roots,check):
    cases=defaultdict(list)
    times=defaultdict(dict)
    for x in parse(target/"cases.tsv"):
        cases[x["graph"],x["source"]].append(x)
    for x in parse(target/"query.tsv"):
        key=x["graph"],x["source"]
        ix=x["style"],x["replay"],x["method"],x["round"],x["n"]
        assert ix not in times[key] and x["build_ns"]>=0 and x["query_ns"]>0
        times[key][ix]=x
    assert set(times)==set(cases)=={(g,s) for g in GRAPHS for s in roots[g]}
    diagnostics=[]
    summary=[]
    for (g,s),items in sorted(cases.items()):
        assert len({x["target"] for x in items})==len(items)<=256
        sample,pairs=[],[]
        counts=Counter()
        for i,x in enumerate(items,1):
            d,r=x["d"],x["r"]
            assert 1<=d<=r<=7 and d<=6 and x["warm"]==(i%5==0)
            if x["warm"]:
                assert not x["keep"]
                continue
            sample.append((d,r,x["k"]))
            c=classify(x)
            counts[c]+=1
            assert x["keep"]==(counts[c]<=32)
            if x["keep"]:
                k=r if r<=6 else d
                pairs.extend([(d,r,k-1),(d,r,k)])
                if r==7 and d<6:pairs.append((d,r,6))
        expected=set()
        table=times[g,s]
        for style,flow in enumerate((sample,pairs,pairs)):
            if style==2 and len(items)<5:continue
            n=len(flow)
            need=sum(d<k and d<r for d,r,k in flow)
            yes=sum(d<r<=k for d,r,k in flow)
            if style<2:
                diagnostics.append(dict(graph=g,source=s,style=style,candidates=len(items),test=len(sample),
                    **{k:counts[k] for k in ("same","one","long","lost")},n=n,unresolved=need,detours=yes))
            for m in METHODS:
                if m=="lru" and style:continue
                for p in (0,1):
                    for a in sorted({min(n,12)} if m=="lru" else {n,min(12,n),min(100,n),min(500,n)}):
                        for r in range(-1 if m in ("reverse","endpoint","adaptive") else 0,5):
                            expected.add((style,p,m,r,a))
                        rows=[table[style,p,m,r,a] for r in range(5)]
                        if a==n and m in ("reverse","endpoint","adaptive"):
                            assert table[style,p,m,-1,a]["roots"]==need
                        if a!=n and m!="lru":continue
                        b=median(x["build_ns"] for x in rows)
                        q=median(x["query_ns"] for x in rows)
                        total=median(x["query_ns"]+x["build_ns"] for x in rows)
                        summary.append(dict(graph=g,source=s,style=style,replay=p,method=m,n=a,
                            build_ns=b,query_ns=q,total_ns=total,bytes=max(x["bytes"] for x in rows),
                            **{field:table.get((style,p,m,-1,a),{}).get(field,"") for field in
                               ("roots","expanded","scans","hits","internal_hits")}))
        assert set(table)==expected,(g,s,set(table)^expected)
    write(target/"support.tsv",diagnostics,check)
    for x in summary:
        x["bytes"]=x.pop("bytes")
    write(target/"streams.tsv",summary,check)

if __name__=="__main__":
    assert sys.argv[1] in ("assemble","verify")
    verify=sys.argv[1]=="verify"
    folder=BASE if len(sys.argv)==2 else Path(sys.argv[2])
    if not verify:assemble(folder)
    manifest=json.loads((folder/"sources.json").read_text())
    assert set(manifest)==set(GRAPHS)
    roots={}
    for g,info in manifest.items():
        rows=info["selected"]
        roots[g]=[x["source"] for x in rows]
        assert len(set(roots[g]))==8 and not set(roots[g]).intersection(info["excluded"])
        assert [x["degree"]>info["median"] for x in rows]==[False]*4+[True]*4
        assert info["sha256"]==json.loads(Path("dataset/frozen",g+".json").read_text())["edges_sha256"]
    for mode in ("build","query"):
        spec=json.loads((folder/(mode+".json")).read_text())
        for path,value in spec["outputs"].items():assert digest(folder/path)==value
        for path,value in spec["sources"].items():
            assert digest(folder/"sources.json" if path.endswith("/sources.json") else Path(path))==value,path
    build(folder,roots,verify)
    queries(folder,roots,verify)
    print("validated 175 construction groups, 56 single-source panels")
