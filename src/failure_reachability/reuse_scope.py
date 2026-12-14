"""Count query-local and cross-request reuse on the frozen first-pass streams."""
import csv
import subprocess
import argparse
import json
from statistics import median
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from arrival_replay import tasks, stream_key
from native_archive import (ACTIVE, BASE, CROSS, CURVES, EXTRA, FLAGS, HERE, KEY, MATCHED,
                            OUT, PAIRED, PRIOR, digest, read, records, verify, workload)

FILE=OUT/"arrival-reuse.tsv"
FIELDS=(*KEY,"local_scans","persistent_scans","within_hits","cross_hits","internal_cross_hits")
DIR=BASE/"threshold"
SOURCE=HERE/"reuse_scope.cpp"

TIMES=[f"{name}_ns_{r}" for r in range(5) for name in ("local","persistent")]

def collect(args):
    DIR.mkdir(parents=True,exist_ok=True)
    exe=DIR/"scope"
    subprocess.run(["g++",*FLAGS,SOURCE,"-o",exe],check=True)
    groups=defaultdict(list)
    for item in tasks():
        groups[item["graph"]].append(item)
    roots={PRIOR:args.curves,EXTRA:args.cross,MATCHED:args.paired,ACTIVE:args.cross/"wiki-active-support"}
    def run(job):
        cpu,(g,batch)=job
        edges=Path(f"dataset/prepared/{g}.edges")
        verify(edges,batch[0]["graph_sha256"])
        inputs=[]
        for x in batch:
            protocol,graph,group,profile=stream_key(x)
            file=workload(roots[protocol]/graph/f"group-{group}",protocol,profile)
            verify(file,x["input_sha256"])
            inputs.append(file)
        n=read(Path(f"dataset/frozen/{g}.json"))["nodes"]
        data=subprocess.check_output(["taskset","-c",str(cpu),"prlimit","--as=8589934592","--",
                                       exe,str(n),edges,*inputs],text=True)
        return [(*stream_key(batch[int(i)]),*vals) for i,*vals in (s.split() for s in data.splitlines())]
    with ThreadPoolExecutor(7) as pool, args.file.open("w") as f:
        out=csv.writer(f,delimiter="\t",lineterminator="\n")
        out.writerow((*FIELDS,*TIMES))
        for rows in pool.map(run,enumerate(groups.items())):
            out.writerows(rows)

    meta=dict(binary=digest(exe),flags=FLAGS,slots=4096,threads=1,workers=7,limit_gib=8,
              source=digest(SOURCE),header=digest(HERE/"demand.hpp"),data=digest(args.file),
              input=digest(OUT/"native-manifest.json"))
    args.file.with_suffix(".json").write_text(json.dumps(meta,indent=2)+"\n")


def check(file):
    meta=read(file.with_suffix(".json"))
    for k,path in [("data",file),("source",SOURCE),("header",HERE/"demand.hpp"),("input",OUT/"native-manifest.json")]:
        verify(path,meta[k])
    expected={stream_key(x):x for x in records(OUT/"arrival-diagnostics.tsv")
              if x["method"]=="adaptive" and x["pass"]=="0"}
    data=records(file)
    assert len(data)==len(expected)==len({stream_key(x) for x in data})==34
    for x in data:
        a=expected[stream_key(x)]
        assert x["persistent_scans"]==a["scans"]
        assert int(x["cross_hits"])+int(x["within_hits"])==int(a["hits"])
        assert 0<=int(x["internal_cross_hits"])<=int(x["cross_hits"])
    print({k:sum(int(x[k]) for x in data) for k in FIELDS[4:]})

    ratios=[median(int(x[TIMES[2*r]])/int(x[TIMES[2*r+1]]) for r in range(5))
            for x in data if int(x["local_scans"])]
    print(len(ratios),sum(t>1 for t in ratios),median(ratios))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["run","verify"])
    p.add_argument("--file",type=Path,default=FILE)
    p.add_argument("--curves",type=Path,default=CURVES)
    p.add_argument("--cross",type=Path,default=CROSS)
    p.add_argument("--paired",type=Path,default=PAIRED)
    args=p.parse_args()
    if args.action=="run":collect(args)
    check(args.file)
