"""Audit and recompute the factorial study, including within-round interactions."""
import argparse
import csv
from collections import defaultdict
import gzip
import io
import json
import math
from pathlib import Path
import random
from statistics import geometric_mean,median
from joint_inputs import ARCHIVE, WORK, HERE, digest
from joint_run import BENCH,FIELDS,FLAGS,METHODS,jobs,matrix

GATE=("write","tight","inplace","push","direct","fused")
PAIRS=[(m,"joint") for m in (*GATE,"staged")]+[
    ("staged","write"),("staged","tight"),("direct","inplace"),("fused","inplace"),
    ("direct","write"),("inplace","write"),("repair","push"),("interaction","joint")]
COUNTS=("scans","extra","primary","secondary")
CHECK="graphs=4261 builds=973504 query_checks=143615584 arms=4 one_hop_push=2 two_hop_push=0 sparse=130"


def table(rows):
    stream=io.StringIO()
    writer=csv.DictWriter(stream,fieldnames=list(rows[0]),delimiter="\t",lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def validate(panel,rows):
    assert len(panel)==7 and len(rows)==9450
    expected={}
    groups=defaultdict(dict)
    for g,x in panel.items():
        assert len(set(x["ids"]))==8 and not set(x["ids"]).intersection(x["excluded"])
        assert [v>x["median"] for v in x["degrees"]]==[False,True]*4
        for key,h,r,order in matrix(g,x["ids"]):
            for pos,idx in enumerate(order):
                expected[g,key,h,r,METHODS[int(idx)]]=pos
    for raw in rows:
        g,key,m=[raw[f] for f in ("graph","ids","method")]
        a={k:int(raw[k]) for k in FIELDS if k not in ("graph","ids","method")}
        h,r=a["h"],a["round"]
        assert expected.pop((g,key,h,r,m),-1)==a["order"]>=0
        assert a["ns"]>0 and a["fingerprint"] and a["bytes"]>0 and 0<=a["peak_kib"]<8*1024**2
        if r>=0:
            assert not any(a[k] for k in COUNTS)
        if h==6 and "," not in key:
            assert min(a[k] for k in ("first_ns","hot_ns","query_hash","truth_hash"))>0
            assert 0<a["yes"]<4096 and a["flips"]>=0
        else:
            assert not any(a[k] for k in FIELDS[-6:])
        groups[g,key,h].setdefault(m,{})[r]=a
    assert not expected and len(groups)==175
    for key,data in groups.items():
        assert len({tuple(a[k] for k in ("bytes","fingerprint",*FIELDS[-4:]))
                    for trials in data.values() for a in trials.values()})==1,key
        d={m:data[m][-1] for m in METHODS}
        assert len({d[m]["scans"] for m in METHODS[:5]+["inplace"]})==1
        assert len({d[m]["primary"]+d[m]["secondary"] for m in METHODS[:4]})==1
        for m in ("staged","write"):
            assert not d[m]["primary"] and not d[m]["extra"]
        for k in COUNTS:
            assert d["joint"][k]==d["tight"][k]
        assert d["joint"]["extra"]<=d["joint"]["scans"]
    for g,x in panel.items():
        batch=groups[g,",".join(map(str,x["ids"])),6]
        for m in METHODS:
            for field in (*COUNTS,"bytes"):
                assert batch[m][-1][field]==sum(groups[g,str(v),6][m][-1][field] for v in x["ids"])
    return groups


def bounds(values):
    rng=random.Random(61507)
    # Four low- and four high-degree sources per graph, in alternating order.
    strata=[[math.log(v) for v in a[p::2]] for a in values for p in (0,1)]
    sample=sorted(sum(sum(rng.choices(a,k=4)) for a in strata)/56 for _ in range(20000))
    return math.exp(sample[99]),math.exp(sample[19899])


def fmt(x):
    return f"{x:.6f}"


def metrics(data,h,single):
    out={}
    for m,rows in data.items():
        a=rows[-1]
        t=[rows[r] for r in range(5)]
        out[m]=dict(ns=median(x["ns"] for x in t),peak_kib=max(x["peak_kib"] for x in t),
                    bytes=a["bytes"],**{k:a[k] for k in COUNTS})
        if single and h==6:
            out[m].update(first_ns=fmt(median(x["first_ns"] for x in t)/4096),
                          hot_ns=fmt(median(x["hot_ns"] for x in t)/32768),
                          total_ns=median(x["ns"]+x["first_ns"] for x in t),yes=a["yes"],flips=a["flips"])
        else:
            out[m].update(first_ns="",hot_ns="",total_ns="",yes="",flips="")
    return out


def evaluate(panel,rows):
    groups=validate(panel,rows)
    reports,per_graph,units=[],[],[]
    criteria={}
    for h,width in ((6,1),(2,1),(4,1),(6,8)):
        main=(h,width)==(6,1)
        cases={}
        for g,x in panel.items():
            ids=list(map(str,x["ids"]))
            keys=ids if width==1 else [",".join(ids)]
            cases[g]=[(key,groups[g,key,h]) for key in keys]
            for key,data in cases[g]:
                ms=metrics(data,h,width==1)
                for m in METHODS:
                    units.append(dict(graph=g,ids=key,h=h,width=width,method=m,**ms[m]))
        for ref,cand in PAIRS:
            wins=stable=0
            worst=(float("inf"),"","")
            values=[]
            for g,items in cases.items():
                vs=[]
                for key,data in items:
                    pair=[]
                    for r in range(5):
                        def cost(m):
                            return data[m][r]["ns"]
                        if ref=="interaction":
                            ratio=cost("write")*cost("tight")/(cost("staged")*cost("joint"))
                        else:
                            ratio=cost(ref)/cost(cand)
                        pair.append(ratio)
                    v=median(pair)
                    vs.append(v)
                    wins+=v>1
                    stable+=min(pair)>1
                    worst=min(worst,(v,g,key))
                values.append(vs)
                per_graph.append(dict(graph=g,h=h,width=width,reference=ref,candidate=cand,
                                      ratio=fmt(geometric_mean(vs)),wins=sum(v>1 for v in vs)))
            ratios=[geometric_mean(vs) for vs in values]
            mean=geometric_mean(ratios)
            omit=min(geometric_mean(ratios[:i]+ratios[i+1:]) for i in range(7))
            low,high=bounds(values) if main else (None,None)
            criterion="diagnostic"
            if main and cand=="joint" and ref in GATE:
                criteria[ref]=bool(mean>=1.05 and wins>=29 and low>1 and omit>1)
                criterion="pass" if criteria[ref] else "fail"
            reports.append(dict(h=h,width=width,reference=ref,candidate=cand,ratio=fmt(mean),
                                lower99=fmt(low) if main else "",upper99=fmt(high) if main else "",
                                wins=wins,n=56 if width==1 else 7,stable=stable,loo_min=fmt(omit),
                                worst=fmt(worst[0]),worst_graph=worst[1],worst_ids=worst[2],criterion=criterion))
    assert set(criteria)==set(GATE)
    summary=[]
    for h,width in ((6,1),(2,1),(4,1),(6,8)):
        for m in METHODS:
            subset=[a for a in units if (a["h"],a["width"],a["method"])==(h,width,m)]
            q=h==6 and width==1
            summary.append(dict(h=h,width=width,method=m,build_ms=fmt(sum(a["ns"] for a in subset)/1e6),
                                peak_kib=max(a["peak_kib"] for a in subset),
                                **{k:sum(a[k] for a in subset) for k in ("bytes",*COUNTS)},
                                first_ns=fmt(median(float(a["first_ns"]) for a in subset)) if q else "",
                                hot_ns=fmt(median(float(a["hot_ns"]) for a in subset)) if q else "",
                                total_ms=fmt(sum(a["total_ns"] for a in subset)/1e6) if q else ""))
    return {"comparisons.tsv":table(reports),"units.tsv":table(units),
            "graphs.tsv":table(per_graph),"costs.tsv":table(summary)},criteria


def collect(folder):
    conf=json.loads((WORK/"protocol.json").read_text())
    assert digest(BENCH)==conf["binary"] and digest(WORK/"sources.json")==conf["inputs"]
    conf["sources"][str(HERE/"joint_summary.py")]=digest(HERE/"joint_summary.py")
    for path,hashval in conf["sources"].items():
        assert digest(path)==hashval,path
    for name in ("test","san"):
        assert (WORK/(name+".txt")).read_text().strip()==CHECK
        conf[name]=digest(WORK/name)
    conf["checks"]=CHECK
    panel=json.loads((WORK/"sources.json").read_text())
    rows=[]
    for _,g,i,_ in jobs(panel):
        with (WORK/f"trials/{g}-{i}.tsv").open() as f:
            rows.extend(csv.DictReader(f,fieldnames=FIELDS,delimiter="\t"))
    values,conf["criteria"]=evaluate(panel,rows)
    folder.mkdir(exist_ok=True,parents=True)
    (folder/"sources.json").write_bytes((WORK/"sources.json").read_bytes())
    (folder/"rounds.tsv.gz").write_bytes(gzip.compress(table(rows).encode(),mtime=0))
    conf["raw"]=digest(folder/"rounds.tsv.gz")
    for path,contents in values.items():
        (folder/path).write_text(contents)
    (folder/"protocol.json").write_text(json.dumps(conf,indent=2)+"\n")


def verify(folder):
    conf=json.loads((folder/"protocol.json").read_text())
    assert digest(folder/"rounds.tsv.gz")==conf["raw"] and digest(folder/"sources.json")==conf["inputs"]
    assert conf["checks"]==CHECK and conf["threads"]==1 and 1<=conf["workers"]<=24
    assert [conf[k] for k in ("limit_gib","repeats","source_seed","order_seed","bootstrap_seed","queries","replay")]==[8,5,61501,61513,61507,4096,8]
    assert conf["flags"]==FLAGS and all(len(conf[k])==64 for k in ("binary","test","san"))
    for path,hashval in conf["sources"].items():
        assert digest(path)==hashval,path
    panel=json.loads((folder/"sources.json").read_text())
    with gzip.open(folder/"rounds.tsv.gz","rt") as f:
        rows=list(csv.DictReader(f,delimiter="\t"))
    values,criteria=evaluate(panel,rows)
    assert criteria==conf["criteria"]
    for path,contents in values.items():
        assert (folder/path).read_text()==contents,path
    print("175 groups, 9450 rows, 56 query panels verified",criteria,"accepted",all(criteria.values()))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["collect","verify"])
    p.add_argument("--folder",type=Path,default=ARCHIVE)
    a=p.parse_args()
    if a.mode=="collect":
        collect(a.folder)
    verify(a.folder)
