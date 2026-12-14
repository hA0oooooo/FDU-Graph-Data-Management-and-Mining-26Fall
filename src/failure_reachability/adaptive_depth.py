"""Post-confirmation control for final depth, on sample streams only."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from statistics import geometric_mean, median
import subprocess
from adaptive_run import OUT, WORK, SRC, FIELDS, fresh_flows, old_flows, digest, records, load

FIXED=[f"fix{h}-{b}" for b in (0,1) for h in range(7)]
METHODS=["front-0",*FIXED]
DATA=OUT/"depth.tsv"
META=OUT/"depth.json"

def run(cpus):
    assert len({Path(f"/sys/devices/system/cpu/cpu{i}/topology/thread_siblings_list").read_text()
                for i in cpus})==len(cpus) and set(cpus)<=os.sched_getaffinity(0)
    config=load(OUT/"confirmation.json")
    for f,h in config["code"].items():assert digest(Path(f))==h
    binary=WORK/"depth"
    subprocess.run(["g++",*config["flags"],SRC/"adaptive_eval.cpp","-o",binary],check=True)
    assert digest(binary)==config["binary"]
    graphs,new=fresh_flows()
    _,old=old_flows()
    lanes=[defaultdict(list) for _ in cpus]
    fingerprints={}
    for g,meta in graphs.items():assert digest(Path(f"dataset/prepared/{g}.edges"))==meta["sha256"]
    for i,(g,s,split,root,profiles) in enumerate(new+old):
        if "sample" not in profiles:continue
        fingerprints[f"{g}/{s}"]=digest(root/"sample.tsv")
        lanes[i%len(cpus)][g,split].append(f"{s},{root},sample")
    def worker(task):
        cpu,lane=task
        out=[]
        for (g,split),items in lane.items():
            cmd=["taskset","-c",str(cpu),"prlimit","--as=8589934592","--",binary,str(graphs[g]["nodes"]),
                 f"dataset/prepared/{g}.edges",",".join(METHODS),"5",*items]
            for line in subprocess.check_output(cmd,text=True).splitlines():
                out.append(f"{g}\t{split}\t{line}\n")
        return "".join(out)
    with ThreadPoolExecutor(len(cpus)) as pool:
        DATA.write_text(FIELDS.replace(" ","\t")+"\n"+"".join(pool.map(worker,zip(cpus,lanes))))
    spec=dict(binary=digest(binary),data=digest(DATA),workers=len(cpus),limit_gib=8,inputs=fingerprints,
              methods=METHODS,rounds=5)
    META.write_text(json.dumps(spec,indent=2)+"\n")

def verify():
    spec=load(META)
    assert spec["binary"]==load(OUT/"confirmation.json")["binary"] and digest(DATA)==spec["data"]
    streams={(x["graph"],str(x["source"])):x for stage in ["development","confirmation"]
             for x in load(OUT/f"{stage}.json")["streams"] if x["profile"]=="sample"}
    assert spec["inputs"]=={f"{g}/{s}":x["sha256"] for (g,s),x in streams.items()}
    data=defaultdict(dict)
    for x in records(DATA):
        k=x["graph"],x["source"]
        m,r=x["method"],int(x["round"])
        assert x["profile"]=="sample" and x["warm"]=="0" and int(x["n"])==streams[k]["n"]
        assert x["split"]==streams[k]["split"] and r not in data[k,m]
        data[k,m][r]=x
    assert set(data)=={(k,m) for k in streams for m in METHODS}
    for (k,m),a in data.items():
        assert set(a)==set(range(-1,5)) and len({(x["work"],x["radius"]) for x in a.values()})==1
        assert int(a[0]["work"])<=65536
        if m=="front-0":assert 4*int(a[0]["work"])<=int(a[0]["paid"])
    def total(k,m,r):
        a=data[k,m][r]
        return int(a["first_ns"])+int(a["build_ns"])
    def score(k,m):
        return median(total(k,m,r) for r in range(5))
    def ratio(k,m):
        return median(total(k,m,r)/total(k,"front-0",r) for r in range(5))
    validation=[k for k,x in streams.items() if x["split"]=="validation"]
    new=[k for k,x in streams.items() if x["split"]=="new"]
    assert len(validation)==28 and len(new)==56
    best=min(FIXED,key=lambda m:geometric_mean(score(k,m) for k in validation))
    print("validation choice",best)
    for name in [*FIXED,"same_depth","oracle"]:
        ratios=[]
        for k in new:
            m=name
            if name=="same_depth":
                a=data[k,"front-0"][0]
                m="fix"+a["radius"]+"-0"
                assert data[k,m][0]["work"]==a["work"] and data[k,m][0]["radius"]==a["radius"]
            if name=="oracle":m=min(FIXED,key=lambda t:score(k,t))
            ratios.append(ratio(k,m))
        print(name,round(geometric_mean(ratios),4),sum(x>1 for x in ratios),len(ratios))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["run","verify"])
    p.add_argument("cpus",type=int,nargs="*")
    args=p.parse_args()
    if args.action=="run":run(args.cpus)
    verify()
