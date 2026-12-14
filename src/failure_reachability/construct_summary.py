"""Rebuild the construction comparisons from the paired archive, without graph data."""
import argparse
import csv
import gzip
import io
import json
import math
from pathlib import Path
import random
import statistics as st
from collections import defaultdict

from construct_inputs import WORK, ARCHIVE, HERE, digest
from construct_run import CASES, FLAGS, FIELDS, METHODS, matrix, split

REFS = {"events":["inplace"], "shared":["separate"], "mix":["push","repair"]}
PRIMARY = {"events":(6,1), "shared":(6,8), "mix":(6,1)}
NA=2**32-1


def table(rows):
    buffer=io.StringIO()
    writer=csv.DictWriter(buffer,fieldnames=list(rows[0]),delimiter="\t",lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def validate(inputs,records):
    assert set(inputs)=={"cit-Patents","email-Eu-core","soc-LiveJournal1","soc-Pokec","web-BerkStan","web-Google","wiki-Talk"}
    groups=defaultdict(dict)
    wanted={}
    for g,x in inputs.items():
        assert len(set(x["ids"]))==8 and not set(x["ids"]).intersection(x["excluded"])
        assert [d>x["median"] for d in x["degrees"]]==[False,True]*4
        for k,h,r,order in matrix(g,x["ids"]):
            for pos,i in enumerate(order):
                wanted[g,k,h,r,METHODS[int(i)]]=pos
    for record in records:
        g,key,m=map(record.get,("graph","ids","method"))
        a={k:int(record[k]) for k in FIELDS if k not in ("graph","ids","method")}
        h,r=a["h"],a["round"]
        assert wanted.pop((g,key,h,r,m),-1)==a["order"]>=0,("duplicate or bad order",g,key,h,r,m)
        assert a["ns"]>0 and a["bytes"]>0 and 0<=a["peak_kib"]<8*1024**2
        assert a["fingerprint"]>0
        if r>=0:
            assert not any(a[k] for k in ("scans","extra","primary","secondary"))
        if r==-1 and m=="direct" and h==6 and "," not in key:
            assert 0<=a["path"]<NA and 0<=a["other"]<NA and a["path"]!=a["other"]
        else:
            assert a["path"]==a["other"]==NA
        groups[g,key,h].setdefault(m,{})[r]=a
    assert not wanted,("missing",len(wanted))
    for group,data in groups.items():
        assert len({(a["fingerprint"],a["bytes"]) for rows in data.values() for a in rows.values()})==1,group
        d={m:rows[-1] for m,rows in data.items()}
        n=d["direct"]["scans"]
        if "events" in d:
            assert n==d["events"]["scans"]==d["inplace"]["scans"]
            for key in ("extra","secondary"):
                assert d["events"][key]==d["inplace"][key]
            assert d["push"]["secondary"]==d["repair"]["primary"]==0
            assert d["mix"]["primary"]+d["mix"]["secondary"]==d["push"]["primary"]==d["repair"]["secondary"]
        if "shared" in d:
            assert d["shared"]["scans"]<=n==d["shared"]["extra"]==d["separate"]["scans"]==d["separate"]["extra"]
            for key in ("primary","secondary"):
                assert d["shared"][key]==d["separate"][key]
    assert len(groups)==189 and len(records)==7770
    for g,x in inputs.items():
        for size in (2,4,8):
            keys=x["ids"][:size]
            batch=groups[g,",".join(map(str,keys)),6]
            sources=[groups[g,str(v),6] for v in keys]
            for m in set(batch).intersection(sources[0]):
                for metric in ("bytes","scans","extra","primary","secondary"):
                    assert batch[m][-1][metric]==sum(s[m][-1][metric] for s in sources),(g,size,m,metric)
    return groups


def interval(cells):
    rng=random.Random(61441)
    logs=[[math.log(v) for v in vs] for vs in cells.values()]
    if len(logs[0])==1:
        sample=[sum(a[0] for a in rng.choices(logs,k=7))/7 for _ in range(10000)]
    else:
        strata=[a[p::2] for a in logs for p in (0,1)]
        sample=[sum(sum(rng.choices(a,k=4)) for a in strata)/56 for _ in range(10000)]
    sample.sort()
    return [math.exp(sample[i]) for i in (249,9749)]


def fixed(value):
    return f"{value:.6f}"


def compute(inputs,groups):
    by_graph=[]
    results=[]
    unit=[]
    primary=defaultdict(list)
    for h,size in ((2,1),(4,1),(6,1),(6,2),(6,4),(6,8)):
        cases={}
        for g,x in inputs.items():
            ids=x["ids"]
            keys=list(map(str,ids)) if size==1 else [",".join(map(str,ids[:size]))]
            cases[g]=[(key,groups[g,key,h]) for key in keys]
        methods=list(cases[g][0][1])
        for g,items in cases.items():
            for key,data in items:
                for m in METHODS:
                    if m not in data:
                        continue
                    rows=data[m]
                    a=rows[-1]
                    unit.append(dict(graph=g,ids=key,h=h,width=size,method=m,
                        ns=st.median(rows[r]["ns"] for r in range(5)),peak_kib=max(rows[r]["peak_kib"] for r in range(5)),
                        bytes=a["bytes"],scans=a["scans"],extra=a["extra"],primary=a["primary"],secondary=a["secondary"]))
        for cand,refs in dict(REFS,inplace=[],push=["repair"]).items():
            if cand not in methods:
                continue
            for ref in ["direct","fused","faster"]+refs:
                cells={}
                times=[0,0]
                worst=(float("inf"),None,None)
                stable=0
                peaks=[0,0]
                for g,items in cases.items():
                    vs=cells[g]=[]
                    for key,data in items:
                        compare=["direct","fused"] if ref=="faster" else [ref]
                        t=[min(data[m][r]["ns"] for m in compare) for r in range(5)]
                        u=[data[cand][r]["ns"] for r in range(5)]
                        times[0]+=st.median(t)
                        times[1]+=st.median(u)
                        peaks[0]=max(peaks[0],*(data[m][r]["peak_kib"] for m in compare for r in range(5)))
                        peaks[1]=max(peaks[1],*(data[cand][r]["peak_kib"] for r in range(5)))
                        ratios=[a/b for a,b in zip(t,u)]
                        vs.append(st.median(ratios))
                        worst=min(worst,(vs[-1],g,key))
                        stable+=min(ratios)>1
                    by_graph.append(dict(graph=g,h=h,width=size,candidate=cand,reference=ref,
                                         ratio=fixed(st.geometric_mean(vs)),wins=sum(v>1 for v in vs),n=len(vs)))
                ratios=[st.geometric_mean(vs) for vs in cells.values()]
                mean=st.geometric_mean(ratios)
                lo,hi=interval(cells)
                omit=[st.geometric_mean(ratios[:i]+ratios[i+1:]) for i in range(7)]
                wins=sum(v>1 for vs in cells.values() for v in vs)
                n=sum(map(len,cells.values()))
                required=(h,size)==PRIMARY.get(cand) and ref!="faster"
                if required:
                    passed=lo>1 and min(omit)>1 and wins>=(29 if size==1 else 5)
                    if ref in ("direct","fused"):
                        passed=passed and mean>=1.05
                    primary[cand].append(passed)
                results.append(dict(h=h,width=size,candidate=cand,reference=ref,ratio=fixed(mean),
                    lower=fixed(lo),upper=fixed(hi),wins=wins,n=n,all_five_wins=stable,
                    loo_min=fixed(min(omit)),loo_max=fixed(max(omit)),worst=fixed(worst[0]),
                    worst_graph=worst[1],worst_ids=worst[2],reference_ms=fixed(times[0]/1e6),
                    candidate_ms=fixed(times[1]/1e6),reference_peak_kib=peaks[0],candidate_peak_kib=peaks[1],
                    criterion=("pass" if passed else "fail") if required else "diagnostic"))
    assert {k:len(v) for k,v in primary.items()}=={"events":3,"shared":3,"mix":4}
    verdict={k:all(v) for k,v in primary.items()}
    return {"comparisons.tsv":table(results),"graphs.tsv":table(by_graph),"units.tsv":table(unit)},verdict


def collect(folder):
    meta=json.loads((WORK/"protocol.json").read_text())
    assert meta["binary"]==digest(WORK/"bench")
    meta["sources"][str(HERE/"construct_summary.py")]=digest(HERE/"construct_summary.py")
    inputs=json.loads((WORK/"sources.json").read_text())
    assert meta["inputs"]==digest(WORK/"sources.json")
    rows=[]
    for _,g,i,_ in split(inputs):
        with (WORK/f"trials/{g}-{i}.tsv").open() as f:
            rows.extend(csv.DictReader(f,fieldnames=FIELDS,delimiter="\t"))
    values,meta["accepted"]=compute(inputs,validate(inputs,rows))
    meta["tests"]={}
    for case in CASES:
        files=[WORK/(case+suffix) for suffix in ("","-san")]
        report=[p.with_suffix(".txt").read_text().strip() for p in files]
        assert report[0]==report[1]
        if case=="construct":
            assert report[0]=="graphs=4198 builds=264474 query_checks=111246408"
        meta["tests"][case]=dict(stdout=report[0],hashes=[digest(p) for p in files])
    folder.mkdir(parents=True,exist_ok=True)
    (folder/"sources.json").write_bytes((WORK/"sources.json").read_bytes())
    (folder/"rounds.tsv.gz").write_bytes(gzip.compress(table(rows).encode(),mtime=0))
    meta["raw"]=digest(folder/"rounds.tsv.gz")
    for k,v in values.items():
        (folder/k).write_text(v)
    (folder/"protocol.json").write_text(json.dumps(meta,indent=2)+"\n")


def verify(folder):
    meta=json.loads((folder/"protocol.json").read_text())
    assert meta["inputs"]==digest(folder/"sources.json") and meta["raw"]==digest(folder/"rounds.tsv.gz")
    assert meta["flags"]==FLAGS and meta["threads"]==1 and meta["rounds"]==5 and meta["limit_gib"]==8
    assert 1<=meta["workers"]<=24 and meta["seed"]==61439 and len(meta["binary"])==64
    assert set(meta["tests"])==set(CASES)
    assert meta["tests"]["construct"]["stdout"]=="graphs=4198 builds=264474 query_checks=111246408"
    for path,expected in meta["sources"].items():
        assert digest(path)==expected,path
    with gzip.open(folder/"rounds.tsv.gz","rt") as f:
        rows=list(csv.DictReader(f,delimiter="\t"))
    inputs=json.loads((folder/"sources.json").read_text())
    groups=validate(inputs,rows)
    values,verdict=compute(inputs,groups)
    assert meta["accepted"]==verdict
    for k,v in values.items():
        assert v==(folder/k).read_text(),k
    print(len(groups),"groups",len(rows),"records",verdict)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["collect","verify"])
    p.add_argument("--folder",type=Path,default=ARCHIVE)
    a=p.parse_args()
    if a.mode=="collect":
        collect(a.folder)
    verify(a.folder)
