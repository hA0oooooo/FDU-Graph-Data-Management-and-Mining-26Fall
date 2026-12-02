"""Build global WKRI once per pressure graph and measure its exact local projection."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from run import ROOT, HERE, OUT, digest, workload_spec


def build():
    sources = [HERE/"pressure.cpp", HERE/"parallel_tail.hpp", HERE.parent/"cover/capacity.cpp", HERE.parent/"cover/labels.cpp",
               HERE.parent/"cover/label_row.hpp", ROOT/"src/benchmark_metrics.hpp"]
    flags = ["-O3", "-std=c++17", "-march=native", "-fopenmp"]
    config = dict(compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip(),
                  flags=flags, sources={str(s.relative_to(ROOT)):digest(s) for s in sources})
    key = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    cache = ROOT/"cache/wkri"/key
    cache.mkdir(parents=True, exist_ok=True)
    exe = cache/"run"
    if not exe.exists():
        with TemporaryDirectory(dir=cache) as tmp:
            staged = Path(tmp)/"run"
            subprocess.run(["g++", *flags, sources[0], "-o", staged], check=True)
            staged.replace(exe)
    return exe, config


def process(graph, cpus, pct, memory, tail):
    edges = ROOT/"dataset/prepared"/f"{graph}.edges"
    work = ROOT/"dataset/workloads"/graph
    query = work/"benchmark.tsv"
    manifest, split = workload_spec(work, query.name)
    gh, qh = digest(edges), digest(query)
    if (gh,qh) != (manifest["graph_sha256"],split["sha256"]):
        raise ValueError("frozen input hash differs")
    exe, config = build()
    threads = len(cpus)
    base = dict(graph_sha256=gh, query_sha256=qh, threads=threads, query_threads=1, cpu=cpus[0],
                build_cpus=cpus, memory_gib=memory, packed_percent=pct, tail=tail, warmup=1, repeats=5,
                driver_sha256=digest(Path(__file__)), binary_sha256=digest(exe), **config)
    key = hashlib.sha256(json.dumps(base, sort_keys=True).encode()).hexdigest()
    config_dir = OUT/"pressure"/graph/key
    def marker(method):
        return config_dir/method/"receipt.json"
    def select_first(method):
        selected = OUT/method/graph
        selected.parent.mkdir(parents=True,exist_ok=True)
        try:
            selected.symlink_to(os.path.relpath(marker(method).parent, selected.parent),target_is_directory=True)
        except FileExistsError:
            pass
    def existing(m):
        path = marker(m)
        if not path.exists(): return False
        r = json.loads(path.read_text())
        if r["identity"] != dict(base,method=m) or any(digest(path.parent/f)!=h for f,h in r["files"].items()):
            raise RuntimeError(f"{path}: existing measurement differs")
        return True
    if all(existing(m) for m in ("gwkri","lwkri")):
        for method in ("gwkri","lwkri"): select_first(method)
        return
    cache = ROOT/"cache/wkri/pressure"/graph/key
    cache.mkdir(parents=True,exist_ok=True)
    stdout, log = cache/"raw.jsonl", cache/"build.log"
    if not (cache/"complete").exists():
        cap = memory*1024**3
        with stdout.open("w") as s, log.open("w") as err:
            subprocess.run(["taskset","-c",",".join(map(str,cpus)),"prlimit",f"--as={cap}:{cap}","--",
                            exe,str(manifest["nodes"]),edges,query,str(threads),str(pct),str(cpus[0]),tail],
                           stdout=s,stderr=err,check=True,env=dict(os.environ,KHOP_QUERY_REPEATS="5",
                           OMP_WAIT_POLICY="PASSIVE",GOMP_CPU_AFFINITY=" ".join(map(str,cpus))))
        (cache/"complete").write_text("completed\n")
    with query.open() as f:
        truth = "".join(str(int(0<=int(q["d"])<=int(q["k"]))) for q in csv.DictReader(f,delimiter="\t"))
    results = [json.loads(s) for s in stdout.read_text().splitlines()]
    if [r["method"] for r in results]!=["gwkri","lwkri"] or len(truth)!=split["queries"]:
        raise ValueError("incomplete pressure build or inputs")
    for raw in results:
        method = raw.pop("method")
        bits = raw.pop("answers")
        if bits!=truth or raw["repeats"]!=5: raise ValueError(f"{graph}/{method}: frozen truth differs")
        if existing(method):
            select_first(method)
            continue
        dest = marker(method).parent
        dest.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=dest.parent) as tmp:
            stage = Path(tmp)/"result"; stage.mkdir()
            answers = stage/"answers.tsv"
            answers.write_text("answer\n"+"".join(f"{a}\n" for a in bits))
            m = dict(graph=graph,method=method,status="verified",queries=len(bits),mismatches=0,
                     cpu=cpus[0],threads=threads,query_threads=1,memory_gib=memory,graph_sha256=gh,
                     query_sha256=qh,answers_sha256=digest(answers),mean_us=raw["batch_ns"]/len(bits)/1000,
                     builder=("packed-global" if pct==100 else f"packed-{tail}-global") if method=="gwkri" else "global-then-project",
                     **raw)
            if method=="lwkri":m.pop("entries")
            # Shared process peak includes the global materialization also used to build the local index.
            receipt=dict(identity=dict(base,method=method),metrics=m,files={"answers.tsv":digest(answers)})
            (stage/"receipt.json").write_text(json.dumps(receipt,indent=2,sort_keys=True)+"\n")
            stage.rename(dest)
        select_first(method)
        print(graph,method,m["status"],m["build_s"],m["mean_us"],flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graphs",nargs="+",required=True)
    p.add_argument("--cpus",nargs="+",type=int,required=True)
    p.add_argument("--packed-percent",type=int,default=25)
    p.add_argument("--memory-gib",type=int,default=256)
    p.add_argument("--tail",choices=("scalar","wave"),default="wave")
    a=p.parse_args()
    for g in a.graphs: process(g,a.cpus,a.packed_percent,a.memory_gib,a.tail)
