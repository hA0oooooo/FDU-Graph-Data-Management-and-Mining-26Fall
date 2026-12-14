"""Reproduce the held-out decision without retuning on confirmation data."""
import argparse
import json
import math
import random
import shutil
from collections import defaultdict
from pathlib import Path
from statistics import geometric_mean as geo, median

from adaptive_run import ARMS, FIXED, FRONT, KNOBS, OLD, OUT, WORK, digest, load, records

def require(ok,why):
    if not ok:raise ValueError(why)

def save(path,data,audit):
    if audit:
        require(path.read_text()==data,str(path))
    else:path.write_text(data)

def save_table(path,rows,audit):
    text="\t".join(rows[0])+"\n"+"".join("\t".join(map(str,x.values()))+"\n" for x in rows)
    save(path,text,audit)

def freeze(stage,dest,audit):
    path=dest/f"{stage}.tsv"
    meta=dest/f"{stage}.json"
    if not audit:
        root=WORK/stage
        dest.mkdir(exist_ok=True,parents=True)
        shutil.copy(root/"protocol.json",meta)
        shutil.copy(root/"rounds.tsv",path)
    spec=load(meta)
    require(spec["stage"]==stage and spec["rounds"]==5 and spec["data"]==digest(path),"protocol")
    for f,h in spec["code"].items():require(digest(Path(f))==h,f)
    cells={}
    warm=set()
    for st in spec["streams"]:
        g,s,p=st["graph"],st["source"],st["profile"]
        if stage=="confirmation":
            info=next(x for x in frozen[g]["selected"] if x["source"]==s)["flows"][p]
            require((st["n"],st["sha256"])==(info["rows"],info["sha256"]),"stream mismatch")
        if p=="warm":
            if st["n"]:warm.add((g,s))
        else:
            require((g,s,p) not in cells and st["n"]>0,"source repeated")
            cells[g,s,p]=st
    if stage=="confirmation":
        require(warm=={(g,y["source"]) for g,c in frozen.items() for y in c["selected"]
                       if y["flows"]["warm"]["rows"]},"missing preheat")
        expected={(g,y["source"],p) for g,c in frozen.items() for y in c["selected"]
                  for p,f in y["flows"].items() if f["rows"] and p!="warm"}
        require(expected==set(cells),"missing source or profile")
    else:
        old=load(OLD/"sources.json")
        require({(g,x["source"]) for g,v in old.items() for x in v["selected"]}==
                {(g,s) for g,s,p in cells if p=="sample"},"development pool")
    data=defaultdict(dict)
    for row in records(path):
        x={k:int(v) if k not in ("graph","profile","split","method") else v for k,v in row.items()}
        g,s,p,m,h,r=[x[k] for k in ("graph","source","profile","method","warm","round")]
        k=g,s,p,m,h
        st=cells[g,s,p]
        require(x["n"]==st["n"] and x["split"]==st["split"] and r not in data[k],"cell mismatch")
        require(x["first_ns"]>0 and (r<0 or x["replay_ns"]>0),"missing timing")
        if x["radius"]>=0 and not m.startswith(("fix","h")):
            require(4*x["work"]<=x["paid"] and x["work"]<=65536,"overdraft")
        data[k][r]=x
    keys={(g,s,p,m,h) for g,s,p in cells for m in spec["methods"]
          for h in ([0,1] if p=="paired" and (g,s) in warm else [0])}
    require(set(data)==keys,"coverage")
    for (*_,h),rounds in data.items():
        require(set(rounds)==set(range(0 if h else -1,5)),"rounds")
        require(len({(r["radius"],r["work"],r["paid"],r["bytes"]) for r in rounds.values()})==1,
                "instrumentation changed state")
    return data,spec

def get(x,metric):
    return x["first_ns"]+x["build_ns"] if metric=="total" else x[metric]

def med(block,metric="total"):
    return median(get(block[i],metric) for i in range(5))

def decide(data,meta):
    require(meta["methods"]==FIXED+KNOBS+ARMS,"development arms")
    scores={}
    for split in ("tune","validation"):
        scores[split]={}
        for m in meta["methods"]:
            a=[med(v) for k,v in data.items() if k[3]==m and v[0]["split"]==split]
            require(len(a)==28,"development stratum")
            scores[split][m]=round(geo(a),4)
    def best(choices,split="validation"):
        return min(choices,key=scores[split].get)
    selected=best(FRONT,"tune")
    size=selected.split("-")[1]
    same=[f"fix{h}-{size}" for h in (0,2,4,6)]
    fixed=best(FIXED)
    trial=best([m for m in KNOBS if m.startswith(("bare","cap"))])
    arms=list(dict.fromkeys([selected,fixed,*same,trial,*FRONT,"bi","sparse","dag","rbfs","direct",
                              "memo","endpoint","guard","auto","plain","mem0"]))
    return dict(candidate=selected,fixed=fixed,same_bytes=best(same),fixed_probe=trial,methods=arms,
                selection="geometric mean of per-source median first plus build (ns)",
                development_sha256=meta["data"],confirmation_inputs=digest(OUT/"inputs.json"),
                predeclared_code=meta["code"],ns=scores)

def selection(dest,verify):
    d,meta=freeze("development",dest,verify)
    choice=decide(d,meta)
    save(dest/"decision.json",json.dumps(choice,indent=2)+"\n",verify)
    print("decision",choice["candidate"],choice["fixed"],choice["same_bytes"],choice["fixed_probe"])
    return choice,d

def ratios(data,profile,warm,method,other,metric):
    result=defaultdict(dict)
    for (g,s,p,m,h),block in data.items():
        if (p,m,h)!=(profile,method,warm):continue
        a=data[g,s,p,other,h]
        result[g][s]=median(get(a[r],metric)/get(block[r],metric) for r in range(5))
    return result

def report_groups(data,choice,dest,audit):
    all_rows=[]
    main=choice["candidate"]
    for name,heated in [("sample",0),("paired",0),("shared",0),("drift",0),("paired",1)]:
        for m in choice["methods"]:
            blocks=[v for k,v in data.items() if k[2:]==(name,m,heated)]
            row=dict(profile=name,warm=heated,method=m,sources=len(blocks),
                     requests=sum(x[0]["n"] for x in blocks))
            for metric in ("total","first_ns","replay_ns","bytes"):
                cells=ratios(data,name,heated,main,m,metric)
                row[metric+"_ratio"]=round(geo(geo(group.values()) for group in cells.values()),6)
                row[metric+"_wins"]=sum(x>1 for group in cells.values() for x in group.values())
            row["median_total_ms"]=round(median(med(x)/1e6 for x in blocks),6)
            row["median_first_ns"]=round(median(med(x,"first_ns")/x[0]["n"] for x in blocks),2)
            row["median_peak_kib"]=median(max(x[i]["peak_kib"] for i in range(5)) for x in blocks)
            all_rows.append(row)
    save_table(dest/"comparison.tsv",all_rows,audit)

def intervals(cells):
    rng=random.Random(71933)
    groups=[]
    means={g:geo(cells[g].values()) for g in sorted(frozen)}
    for g in sorted(frozen):
        for level in ("low","high"):
            group=[math.log(cells[g][x["source"]]) for x in frozen[g]["selected"] if x["layer"]==level]
            require(len(group)==4,"wrong stratum size")
            groups.append(group)
    samples=sorted(math.exp(sum(sum(rng.choices(g,k=4)) for g in groups)/56) for _ in range(10000))
    loo={g:round(geo(x for other,x in means.items() if other!=g),6) for g in means}
    return dict(ratio=round(geo(means.values()),6),lower=round(samples[249],6),upper=round(samples[9749],6),
                leave_one_out=loo,graphs={g:round(x,6) for g,x in means.items()})

def matched_prefixes(dest):
    from adaptive_prefix import ARMS as arms
    cells=defaultdict(dict)
    for x in records(dest/"horizon.tsv"):
        r=int(x["round"])
        if r>=0:
            cells[x["graph"],x["source"],x["profile"],x["method"]][r]=int(x["build_ns"])+int(x["first_ns"])
    common={(g,s) for g,s,p,m in cells if p=="q128"}
    for p in ("q1","q4","q16","q64","q128","sample"):
        def ratio(m):
            return geo(median(cells[g,s,p,m][i]/cells[g,s,p,arms[0]][i] for i in range(5))
                       for g,s in sorted(common))
        print(p,len(common),{m:round(ratio(m),3) for m in arms[1:]})

def explain_depth(data,choice):
    main,other=choice["candidate"],choice["fixed"]
    groups=defaultdict(list)
    for profile in ("sample","paired","shared","drift"):
        cells=ratios(data,profile,0,main,other,"total")
        without=geo(geo(v.values()) for g,v in cells.items() if g not in ("email-Eu-core","wiki-Talk"))
        print(profile,"excluding email and Wiki",round(without,4))
        if profile=="shared":
            rest=[]
            cut=0
            for g,v in cells.items():
                for s,ratio in v.items():
                    x=data[g,s,profile,main,0][-1]
                    if x["blocked"]==x["n"]:
                        cut+=x["n"]
                    else:rest.append(ratio)
            print("all blocked requests",cut,"remaining wins",sum(v>1 for v in rest),len(rest),geo(rest))
        if profile!="sample":continue
        for g,group in sorted(cells.items()):
            depths=[]
            for source,value in group.items():
                a=data[g,source,profile,main,0][0]["radius"]
                b=data[g,source,profile,other,0][0]["radius"]
                groups[(a>b)-(a<b)].append(value)
                depths.append(a)
            print(g,sum(v>1 for v in group.values()),sorted(depths))
    for delta,values in sorted(groups.items()):
        print("depth sign",delta,sum(v>1 for v in values),len(values),round(geo(values),4))

def report(data,development,choice,dest,audit):
    main=choice["candidate"]
    ref=choice["fixed"]
    report_groups(data,choice,dest,audit)
    checks={}
    for m in dict.fromkeys([ref,choice["same_bytes"],choice["fixed_probe"],"bi","sparse","direct"]):
        cells=ratios(data,"sample",0,main,m,"total")
        checks[m]=intervals(cells)
        print(m,checks[m]["ratio"],checks[m]["lower"],checks[m]["upper"])
    tail=[]
    for (g,s,p,m,w),x in development.items():
        if p=="wiki" and m==main:
            baseline=development[g,s,p,"dag",w][-1]["p95_ns"]
            tail.append(dict(source=s,p95=x[-1]["p95_ns"],dag_p95=baseline,
                             ratio=round(x[-1]["p95_ns"]/baseline,5)))
    checks["wiki_stress"]=tail
    checks["passed"]=bool(checks[ref]["lower"]>1 and min(checks[ref]["leave_one_out"].values())>1
                          and len(tail)==2 and max(t["ratio"] for t in tail)<10)
    save(dest/"inference.json",json.dumps(checks,indent=2)+"\n",audit)
    details=[]
    for (g,s,p,m,h),x in sorted(data.items()):
        if m!=main or h:continue
        other=data[g,s,p,ref,0]
        rel=[get(other[r],"total")/get(x[r],"total") for r in range(5)]
        a=x[-1]
        details.append(dict(graph=g,source=s,profile=p,n=a["n"],ratio=round(median(rel),6),
                     wins=sum(t>1 for t in rel),total_ns=med(x),baseline_ns=med(other),
                     median_first_ns=med(x,"first_ns"),baseline_first_ns=med(other,"first_ns"),
                     **{k:a[k] for k in ("radius","work","paid","unresolved","blocked","probes","fallbacks",
                                         "abandoned","p95_ns","max_ns","bytes")}))
    save_table(dest/"sources.tsv",details,audit)
    print("wiki P95 check",tail,"joint criterion",checks["passed"])

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=("select","collect","verify"))
    p.add_argument("--out",type=Path,default=OUT)
    args=p.parse_args()
    inputs=load(OUT/"inputs.json")
    frozen=inputs["graphs"]
    require(inputs["support_sha256"]==digest(OUT/"support.tsv"),"support table")
    require(inputs["previous_sha256"]==digest(OLD/"sources.json"),"old source pool")
    for f,h in inputs["code"].items():require(digest(Path(f))==h,f)
    audit=args.action=="verify"
    choice,development=selection(args.out,args.action!="select")
    if args.action!="select":
        data,meta=freeze("confirmation",args.out,audit)
        require(meta["methods"]==choice["methods"] and meta["code"]==choice["predeclared_code"],
                "confirmation differed from frozen choice")
        require(meta["binary"]==load(args.out/"development.json")["binary"],"binary drift")
        report(data,development,choice,args.out,audit)
        if audit:
            matched_prefixes(args.out)
            explain_depth(data,choice)
