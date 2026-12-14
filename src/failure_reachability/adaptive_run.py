"""Frozen old-source development and held-out single-source measurements."""
import argparse
import json
import os
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from review_eval import digest, records

WORK=Path("cache/failure-reachability/adaptive")
OUT=Path("output/failure-reachability/adaptive")
SRC=Path("src/failure_reachability")
OLD=OUT.parent/"threshold"
WIKI=WORK.parent/"showcase/cross/wiki-active-support/wiki-Talk/group-1/pressure-input-exact.tsv"
FIELDS="graph split source profile n method round warm build_ns first_ns replay_ns p95_ns max_ns bytes peak_kib radius work paid unresolved blocked hits probes fallbacks abandoned writes rejected"
HEADER="source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted\n"
FIXED="direct bi sparse dag rbfs memo endpoint h0 h2 h4 h6".split()
KNOBS="cap0 cap16 cap64 cap256 cap1024 mem0 mem16 mem256 plain".split()
FRONT=["front-"+str(k) for k in (0,1,64)]
FIXED+=[f"fix{h}-{k}" for h in (0,2,4,6) for k in (0,1,64)]
KNOBS+=["bare"+str(k) for k in (0,16,64,256,1024)]
ARMS=["guard","auto",*FRONT]

def load(p):
    return json.loads(p.read_text())

def old_flows():
    src=load(OLD/"sources.json")
    groups=defaultdict(list)
    for x in records(OLD/"cases.tsv"):
        if x["warm"]=="0":
            groups[x["graph"],int(x["source"])].append("\t".join(x[k] for k in
                   "source target k edge tail head d r".split())+"\n")
    jobs=[]
    for g,item in src.items():
        for i,info in enumerate(item["selected"]):
            s=info["source"]
            jobs.append((g,s,"tune" if i%4<2 else "validation","sample",groups[g,s]))
    wk=defaultdict(list)
    for line in WIKI.read_text().splitlines()[1:]:
        wk[int(line.split()[0])].append(line+"\n")
    for s,rows in wk.items():jobs.append(("wiki-Talk",s,"stress","wiki",rows))
    active=[]
    for g,s,split,profile,lines in jobs:
        root=WORK/"old"/g/str(s)
        root.mkdir(parents=True,exist_ok=True)
        (root/"warm.tsv").write_text(HEADER)
        (root/(profile+".tsv")).write_text(HEADER+"".join(lines))
        active.append((g,s,split,root,[profile]))
    return src,active

def fresh_flows():
    frozen=load(OUT/"inputs.json")["graphs"]
    jobs=[]
    for g,x in frozen.items():
        for row in x["selected"]:
            s=row["source"]
            root=WORK/"flows"/g/str(s)
            profiles=[]
            for p in ("sample","paired","shared","drift","warm"):
                assert digest(root/(p+".tsv"))==row["flows"][p]["sha256"]
                if p!="warm" and row["flows"][p]["rows"]:profiles.append(p)
            jobs.append((g,s,"new",root,profiles))
    return frozen,jobs

def run(stage,cpus,methods,rounds):
    data,jobs=old_flows() if stage=="development" else fresh_flows()
    root=WORK/stage
    root.mkdir(parents=True,exist_ok=True)
    if len({Path(f"/sys/devices/system/cpu/cpu{i}/topology/thread_siblings_list").read_text()
            for i in cpus})!=len(cpus) or not set(cpus)<=os.sched_getaffinity(0):
        raise ValueError("use distinct physical cores")
    for g,info in data.items():assert digest(Path(f"dataset/prepared/{g}.edges"))==info["sha256"]
    src=SRC/"adaptive_eval.cpp"
    exe=root/"bench"
    flags="-O3 -std=c++20 -Wall -Wextra -Werror".split()
    subprocess.run(["g++",*flags,src,"-o",exe],check=True)
    deps=subprocess.check_output(["g++",*flags,"-MM",src],text=True).replace("\\\n"," ").split()[1:]
    files={str(Path(f).resolve().relative_to(Path.cwd())):digest(Path(f)) for f in deps+[__file__]}
    protocol=dict(stage=stage,methods=methods,rounds=rounds,workers=len(cpus),threads=1,limit_gib=8,
                  compiler=subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(),
                  flags=flags,code=files,binary=digest(exe),streams=[])
    lanes=[defaultdict(list) for _ in cpus]
    order={"soc-LiveJournal1":0,"soc-Pokec":1,"wiki-Talk":2,"cit-Patents":3}
    for i,(g,s,split,folder,profiles) in enumerate(sorted(jobs,key=lambda x:order.get(x[0],4))):
        for profile in [*profiles,"warm"]:
            f=folder/(profile+".tsv")
            protocol["streams"].append(dict(graph=g,source=s,split=split,profile=profile,
                    n=len(f.read_text().splitlines())-1,sha256=digest(f)))
        lanes[i%len(cpus)][g,split].append(",".join([str(s),str(folder),*profiles]))
    (root/"protocol.json").write_text(json.dumps(protocol,indent=2)+"\n")
    def worker(job):
        cpu,lane=job
        path=root/f"{cpu}.tsv"
        with path.open("w") as f:
            for (g,split),items in lane.items():
                command=["taskset","-c",str(cpu),"prlimit","--as=8589934592","--",exe,str(data[g]["nodes"]),
                         f"dataset/prepared/{g}.edges",",".join(methods),str(rounds),*items]
                result=subprocess.run(command,check=True,stdout=subprocess.PIPE,text=True)
                for line in result.stdout.splitlines():f.write(g+"\t"+split+"\t"+line+"\n")
                f.flush()
                print(cpu,g,split,len(items),flush=True)
        return path
    with ThreadPoolExecutor(len(cpus)) as pool:
        files=list(pool.map(worker,zip(cpus,lanes)))
    dest=root/"rounds.tsv"
    dest.write_text(FIELDS.replace(" ","\t")+"\n"+"".join(f.read_text() for f in files))
    protocol["data"]=digest(dest)
    (root/"protocol.json").write_text(json.dumps(protocol,indent=2)+"\n")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("stage",choices=["development","confirmation"])
    p.add_argument("cores",type=int,nargs="+")
    a=p.parse_args()
    methods=FIXED+KNOBS+ARMS
    if a.stage=="confirmation":
        methods=load(OUT/"decision.json")["methods"]
    run(a.stage,a.cores,methods,5)
