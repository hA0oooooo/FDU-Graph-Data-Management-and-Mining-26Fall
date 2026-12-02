"""Prepare a reusable native ULKR upper index while a large lower build waits for memory."""
import argparse
import json
import os
from pathlib import Path
import resource
import subprocess
import run

def stage(graph, cpu, memory):
    folder=run.ROOT / "cache/ulkr/upper"
    folder.mkdir(parents=True, exist_ok=True)
    binary=folder / "prepare"
    subprocess.run(["c++","-O3","-std=c++17","-march=native",
                    run.ROOT/"src/baselines/ulkr/prepare_upper.cpp","-o",binary],check=True)
    meta,_=run.workload_spec(run.ROOT/"dataset/workloads"/graph,"benchmark.tsv")
    edges=run.ROOT/"dataset/prepared"/(graph+".edges")
    if run.sha(edges)!=meta["graph_sha256"]:
        raise ValueError("graph digest differs")
    binary_hash=run.sha(binary)
    def limit():
        os.sched_setaffinity(0,{cpu})
        resource.setrlimit(resource.RLIMIT_AS,(memory<<30,memory<<30))
    temp=folder/(graph+".partial")
    result=subprocess.run([binary,str(meta["nodes"]),edges,temp],preexec_fn=limit,
                          stdout=subprocess.PIPE,text=True,check=True)
    receipt=json.loads(result.stdout)
    receipt.update(graph_sha256=meta["graph_sha256"],index_sha256=run.sha(temp),
                   binary_sha256=binary_hash,upper_build_threads=1,memory_gib=memory)
    temp.replace(folder/(graph+".bin"))
    tmp_meta=folder/(graph+".json.tmp")
    tmp_meta.write_text(json.dumps(receipt)+"\n")
    tmp_meta.replace(folder/(graph+".json"))

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("graph")
    p.add_argument("--cpu",type=int,required=True)
    p.add_argument("--memory-gib",type=int,required=True)
    a=p.parse_args()
    stage(a.graph,a.cpu,a.memory_gib)
