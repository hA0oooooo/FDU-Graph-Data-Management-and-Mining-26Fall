"""Measure fixed-prefix Wiki pressure tails and recheck all per-query rows."""
import argparse
from collections import defaultdict
import csv
import io
import json
from pathlib import Path
from statistics import median
import subprocess
import tempfile
from adaptive_run import OUT, SRC, WORK, WIKI, HEADER, load, digest, records

TABLE=OUT/"layer-tail.tsv"
META=OUT/"layer-tail.json"
SUMMARY=OUT/"layer-tail.summary.tsv"
TOP=OUT/"layer-tail.worst.tsv"
GRAPH=Path("dataset/prepared/wiki-Talk.edges")
SOURCES={x["source"]:x for x in load(OUT/"development.json")["streams"] if x["profile"]=="wiki"}
ARMS={"exact","restart","front","rev16","bi16","rev64","bi64"}

def write(path,rows,check=False):
    f=io.StringIO()
    out=csv.DictWriter(f,fieldnames=list(rows[0]),delimiter="\t",lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    if check:
        assert path.read_text()==f.getvalue(),path
    else:
        path.write_text(f.getvalue())

def measure(cpu,tmp):
    graph=load(Path("dataset/frozen/wiki-Talk.json"))
    assert graph["edges_sha256"]==digest(GRAPH)
    src=SRC/"layer_tail.cpp"
    exe=tmp/"tail"
    flags=["-std=c++20","-Wall","-Wextra","-Werror","-O3"]
    subprocess.run(["taskset","-c",cpu,"g++",*flags,src,"-o",exe],check=True)
    deps=subprocess.check_output(["g++",*flags,"-MM",src],text=True).replace("\\\n"," ").split()[1:]
    files={str(Path(k).resolve().relative_to(Path.cwd())):digest(Path(k)) for k in deps+[__file__]}
    spec={"graph":digest(GRAPH),"binary":digest(exe),"flags":flags,"code":files,"threads":1,
          "limit_gib":8,"compiler":subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(),
          "rounds":7,"sources":{}}
    rows=[]
    for s,x in sorted(SOURCES.items()):
        path=tmp/"wiki.tsv"
        path.write_text(HEADER+"".join(line+"\n" for line in WIKI.read_text().splitlines()[1:]
                                      if int(line.split()[0])==s))
        assert digest(path)==x["sha256"]
        original=records(path)
        result=subprocess.check_output(["taskset","-c",cpu,"prlimit","--as=8589934592","--",exe,
                                        str(graph["nodes"]),GRAPH,str(s),path],text=True)
        groups=defaultdict(dict)
        for line in result.splitlines():
            source,h,m,r,build,space,*values=line.split()
            arms=groups[int(h),m]
            assert int(source)==s and len(values)==len(original) and int(r) not in arms
            arms[int(r)]=(int(build),int(space),values)
        meta=spec["sources"][s]=dict(sha256=x["sha256"],runs={})
        for (h,m),arms in sorted(groups.items()):
            assert set(arms)==set(range(-1,7)) and len({a[1] for a in arms.values()})==1
            meta["runs"][f"{h}/{m}"]=dict(build_ns=[arms[i][0] for i in range(7)],bytes=arms[-1][1])
            for j,q in enumerate(original):
                scans,probes,bi,growth=map(int,arms[-1][2][j].split(","))
                rows.append(dict(**q,pos=j+1,h=h,method=m,scans=scans if h>=0 else -1,probes=probes,
                                 bi=bi,capacity_delta=growth,**{f"ns{i}":arms[i][2][j] for i in range(7)}))
    write(TABLE,rows)
    spec["table"]=digest(TABLE)
    META.write_text(json.dumps(spec,indent=2)+"\n")

def summarize(check):
    spec=load(META)
    assert spec["table"]==digest(TABLE) and spec["rounds"]==7
    assert spec["graph"]==load(Path("dataset/frozen/wiki-Talk.json"))["edges_sha256"]
    for p,v in spec["code"].items():assert digest(Path(p))==v
    groups=defaultdict(list)
    for row in records(TABLE):
        x={k:int(v) if k!="method" else v for k,v in row.items()}
        groups[x["source"],x["h"],x["method"]].append(x)
    assert {s for s,_,_ in groups}==set(SOURCES)
    summaries=[]
    worst=[]
    for s,x in sorted(SOURCES.items()):
        meta=spec["sources"][str(s)]
        assert meta["sha256"]==x["sha256"]
        keys={(h,m) for g,h,m in groups if g==s}
        assert {f"{h}/{m}" for h,m in keys}==set(meta["runs"])
        heights={h for h,m in keys if h>=0}
        assert heights==set(range(max(heights)+1))
        assert keys=={(-1,"dag")}|{(h,m) for h in heights for m in ARMS}
        def distribution(group,p):
            return [sorted(y[f"ns{i}"] for y in group)[(p*len(group)-1)//100] for i in range(7)]
        ref=distribution(groups[s,-1,"dag"],95)
        for h,m in sorted(keys):
            group=groups[s,h,m]
            assert [r["pos"] for r in group]==list(range(1,x["n"]+1))
            assert all(tuple(z[k] for k in HEADER.split())==tuple(y[k] for k in HEADER.split())
                       for z,y in zip(group,groups[s,-1,"dag"]))
            run=meta["runs"][f"{h}/{m}"]
            assert len(run["build_ns"])==7 and min(run["build_ns"])>0
            loss=0
            for j,y in enumerate(group):
                assert min(y[f"ns{i}"] for i in range(7))>0
                a,b=y["probes"],y["scans"]-y["probes"]
                if h<0:continue
                assert min(a,b)>=0
                full=groups[s,h,"exact"][j]["scans"]
                assert b<=full and (not y["bi"] or b==full)
                if m.startswith(("rev","bi")):
                    block=int(m[-2:])
                    assert 0<=a+b<=2*full+block and abs(a-b)<=block
                loss+=a if y["bi"] else b
            q95=distribution(group,95)
            r=[a/b for a,b in zip(q95,ref)]
            stat=dict(source=s,h=h,method=m,build_ns=median(run["build_ns"]),bytes=run["bytes"],
                      p50_ns=median(distribution(group,50)),p95_ns=median(q95),max_ns=median(distribution(group,100)),
                      first_ratio=round(r[0],5),ratio=round(median(r),5),probes=sum(y["probes"] for y in group),
                      bi_wins=sum(y["bi"] for y in group),scans=sum(y["scans"] for y in group) if h>=0 else -1,
                      loser_scans=loss if h>=0 else -1,grown=sum(y["capacity_delta"]>0 for y in group))
            summaries.append(stat)
            def ns(y):return median(y[f"ns{i}"] for i in range(7))
            for z in sorted(group,key=lambda y:(-ns(y),y["pos"]))[:10]:
                worst.append(dict(**{k:v for k,v in z.items() if not k.startswith("ns")},median_ns=ns(z)))
    write(SUMMARY,summaries,check)
    write(TOP,worst,check)
    print(len(groups),"configurations",sum(map(len,groups.values())),"positions per round")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["run","verify"])
    p.add_argument("--cpu",default="0")
    args=p.parse_args()
    if args.action=="run":
        with tempfile.TemporaryDirectory() as temp:measure(args.cpu,Path(temp))
    summarize(args.action=="verify")
