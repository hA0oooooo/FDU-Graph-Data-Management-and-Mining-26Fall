"""Run the four paired arms and five existing construction controls."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from queue import Queue, Empty
import random
import subprocess
import time
from joint_inputs import HERE, WORK, digest
from construct_run import FLAGS

METHODS="staged write tight joint direct fused inplace push repair".split()
FIELDS="graph ids h round order method ns bytes peak_kib fingerprint scans extra primary secondary first_ns hot_ns query_hash truth_hash yes flips".split()
TEST=Path("tests/failure_joint.cpp")
BENCH=WORK/"bench"


def matrix(g,ids):
    for size in [8,1]:
        for key in ([",".join(map(str,ids))] if size==8 else map(str,ids)):
            for h in ([6] if size==8 else [6,4,2]):
                order=list(range(len(METHODS)))
                random.Random(f"61513/{g}/{key}/{h}").shuffle(order)
                for r in range(-1,5):
                    yield key,h,r,"".join(map(str,order))
                    order=order[2:]+order[:2]


def jobs(panel):
    tasks=[]
    for g,x in panel.items():
        buckets={}
        w={"soc-LiveJournal1":6,"soc-Pokec":4,"wiki-Talk":3}.get(g,1)
        for key,h,r,order in matrix(g,x["ids"]):
            if w==1:
                part=0
            elif "," in key:
                part=r%w
            else:
                part=w+x["ids"].index(int(key))
            buckets.setdefault(part,[]).append((key,h,r,order))
        for part,lines in buckets.items():
            tasks.append((w,g,part,lines))
    # Keep different graph sizes in flight together.
    return sorted(tasks,key=lambda t:(t[2],-t[0]))


def test():
    WORK.mkdir(parents=True,exist_ok=True)
    for name,flags in [("test",FLAGS),("san",FLAGS[:-1]+["-O1","-g","-fsanitize=address,undefined",
                                    "-fno-sanitize-recover=all","-fno-omit-frame-pointer","-no-pie"])]:
        subprocess.run(["g++",*flags,TEST,"-o",WORK/name],check=True)
        result=subprocess.check_output([WORK/name],text=True)
        (WORK/(name+".txt")).write_text(result)
        print(name,result.strip(),flush=True)


def run(cores,until):
    assert len(cores)==len(set(cores)) and 0<len(cores)<=24
    panel=json.loads((WORK/"sources.json").read_text())
    src=HERE/"joint_eval.cpp"
    subprocess.run(["g++",*FLAGS,src,"-o",BENCH],check=True)
    deps=subprocess.check_output(["g++",*FLAGS,"-MM",src],text=True).replace("\\\n"," ").split()[1:]
    paths={Path(p).resolve().relative_to(Path.cwd()) for p in deps}
    paths.update([TEST,HERE/"joint_run.py",HERE/"joint_inputs.py",HERE/"construct_inputs.py",HERE/"construct_run.py"])
    for g,x in panel.items():
        assert x["sha256"]==digest(f"dataset/prepared/{g}.edges")
    conf=dict(flags=FLAGS,compiler=subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(),
              binary=digest(BENCH),threads=1,workers=len(cores),limit_gib=8,repeats=5,
              source_seed=61501,order_seed=61513,bootstrap_seed=61507,queries=4096,replay=8,
              inputs=digest(WORK/"sources.json"),sources={str(f):digest(f) for f in sorted(paths)})
    protocol=WORK/"protocol.json"
    if protocol.exists():
        assert conf==json.loads(protocol.read_text())
    protocol.write_text(json.dumps(conf,indent=2)+"\n")
    folder=WORK/"trials"
    folder.mkdir(exist_ok=True)
    queue=Queue()
    for _,g,i,lines in jobs(panel):
        file=folder/f"{g}-{i}.tsv"
        if not file.exists():
            queue.put((g,lines,file))

    def worker(cpu):
        while True:
            try:
                g,lines,file=queue.get_nowait()
            except Empty:
                return
            text="".join(f"{h} {r} {ids} {order}\n" for ids,h,r,order in lines)
            if until and time.time()>=until:
                raise TimeoutError("experiment closed")
            proc=subprocess.run(["taskset","-c",str(cpu),"prlimit","--as=8589934592","--",BENCH,
                          str(panel[g]["nodes"]),f"dataset/prepared/{g}.edges"],input=text,text=True,
                          check=True,stdout=subprocess.PIPE,timeout=until-time.time() if until else None)
            output=iter(proc.stdout.splitlines())
            data=[]
            for key,h,r,order in lines:
                identity=set()
                for pos,m in enumerate(order):
                    row=next(output).split("\t")
                    assert len(row)==len(FIELDS)-5 and row[0]==METHODS[int(m)]
                    identity.add((row[2],row[4],*row[-4:]))
                    data.append("\t".join([g,key,str(h),str(r),str(pos),*row]))
                assert len(identity)==1,(g,key,h,r)
            assert next(output,None) is None
            file.with_suffix(".part").write_text("\n".join(data)+"\n")
            file.with_suffix(".part").replace(file)
            print(file.stem,len(data),flush=True)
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
