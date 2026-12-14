"""Paired construction trials. Run from the repository root."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from queue import Queue, Empty
import random
import subprocess
import time
from construct_inputs import HERE, WORK, ARCHIVE, digest

FLAGS = "-std=c++20 -Wall -Wextra -Werror -O3".split()
METHODS = "direct fused events inplace mix push repair shared separate".split()
FIELDS = "graph ids h round order method ns bytes peak_kib fingerprint scans extra primary secondary path other".split()
BENCH = WORK / "bench"
CASES = ("construct","mix","shared")


def matrix(graph, ids):
    for size in (8,4,2,1):
        methods = list(range(9)) if size==8 else list(range(7)) if size==1 else [0,1,7,8]
        for group in ([ids[:size]] if size>1 else [[x] for x in ids]):
            key = ",".join(map(str,group))
            for h in ([6] if size>1 else [6,4,2]):
                order = methods.copy()
                random.Random(f"61447/{graph}/{key}/{h}").shuffle(order)
                for r in range(-1,5):
                    order = order[3:]+order[:3] if len(order)==4 else order[2:]+order[:2]
                    yield key,h,r,"".join(map(str,order))


def split(inputs):
    tasks = []
    for g,x in inputs.items():
        # Split expensive rounds across cores, but never split a paired round.
        weights = {"soc-LiveJournal1":16, "soc-Pokec":8, "wiki-Talk":4, "web-BerkStan":2}
        weight = weights.get(g,1)
        groups = {}
        for line in matrix(g,x["ids"]):
            key,h,r,_ = line
            size = key.count(",")+1
            if weight>=8:
                parts = 6 if weight==16 else 3
                if size==8:
                    shard = r%parts
                elif size>1:
                    shard = parts + r%(parts//2)
                else:
                    shard = parts + parts//2 + x["ids"].index(int(key))
            elif weight>=2:
                shard = (r+1)%weight
            else:
                shard = 0
            groups.setdefault(shard,[]).append(line)
        for i,lines in groups.items():
            estimate=sum((k.count(",")+1)*len(order)*(1 if h==6 else .06) for k,h,_,order in lines)
            tasks.append((weight*estimate,g,i,lines))
    return sorted(tasks,reverse=True)


def test():
    WORK.mkdir(parents=True,exist_ok=True)
    for case in CASES:
        for san in (False, True):
            name = case+("-san" if san else "")
            flags = FLAGS[:-1]+["-O1","-g","-fsanitize=address,undefined","-fno-sanitize-recover=all",
                                "-fno-omit-frame-pointer","-no-pie"] if san else FLAGS
            subprocess.run(["g++",*flags,f"tests/failure_{case}.cpp","-o",WORK/name],check=True)
            out=subprocess.check_output([WORK/name],text=True)
            (WORK/(name+".txt")).write_text(out)
            print(name,out.strip(),flush=True)


def run(cores,deadline):
    assert len(cores)==len(set(cores)) and 1<=len(cores)<=24
    inputs=json.loads((WORK/"sources.json").read_text())
    src=HERE/"construct_eval.cpp"
    subprocess.run(["g++",*FLAGS,src,"-o",BENCH],check=True)
    deps=subprocess.check_output(["g++",*FLAGS,"-MM",src],text=True).replace("\\\n"," ").split()[1:]
    paths={Path(x).resolve().relative_to(Path.cwd()) for x in deps}
    paths.update(Path(f"tests/failure_{x}.cpp") for x in CASES)
    paths.update([HERE/"construct_run.py",HERE/"construct_inputs.py"])
    for graph,x in inputs.items():
        assert digest(f"dataset/prepared/{graph}.edges")==x["sha256"]
    conf=dict(compiler=subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(),
              flags=FLAGS,threads=1,workers=len(cores),limit_gib=8,rounds=5,seed=61439,
              binary=digest(BENCH),inputs=digest(WORK/"sources.json"),
              sources={str(x):digest(x) for x in sorted(paths)})
    jobs=Queue()
    folder=WORK/"trials"
    folder.mkdir(exist_ok=True)
    protocol=WORK/"protocol.json"
    if protocol.exists():
        assert json.loads(protocol.read_text())==conf,"Do not mix builds or inputs"
    protocol.write_text(json.dumps(conf,indent=2)+"\n")
    for _,graph,i,lines in split(inputs):
        path=folder/f"{graph}-{i}.tsv"
        if not path.exists():
            jobs.put((graph,lines,path))

    def worker(core):
        while True:
            try:
                graph,lines,path=jobs.get_nowait()
            except Empty:
                return
            payload="".join(f"{h} {r} {key} {order}\n" for key,h,r,order in lines)
            remaining=None if deadline is None else deadline-time.time()
            if remaining is not None and remaining<=0:
                raise TimeoutError("experiment window closed")
            proc=subprocess.run(["taskset","-c",str(core),"prlimit","--as=8589934592","--",BENCH,
                    str(inputs[graph]["nodes"]),f"dataset/prepared/{graph}.edges"],
                    input=payload,text=True,stdout=subprocess.PIPE,check=True,timeout=remaining)
            results=iter(proc.stdout.splitlines())
            text=[]
            for key,h,r,order in lines:
                seen=set()
                for pos,m in enumerate(order):
                    row=next(results).split("\t")
                    assert row[0]==METHODS[int(m)] and len(row)==11
                    seen.add((row[2],row[4]))
                    text.append("\t".join([graph,key,str(h),str(r),str(pos),*row]))
                assert len(seen)==1,(graph,key,h,r,seen)
            assert next(results,None) is None
            path.with_suffix(".part").write_text("\n".join(text)+"\n")
            path.with_suffix(".part").replace(path)
            print(path.stem,len(text),flush=True)

    with ThreadPoolExecutor(len(cores)) as pool:
        list(pool.map(worker,cores))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["test","run"])
    p.add_argument("cores",type=int,nargs="*")
    p.add_argument("--until",type=int)
    a=p.parse_args()
    if a.mode=="test":
        test()
    else:
        run(a.cores,a.until)
