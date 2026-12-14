"""Run paired measurements, each worker pinned to one physical core."""
import argparse
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threshold_inputs import WORK, digest

def run(mode, cores):
    src=Path("src/failure_reachability")/f"threshold_{mode}.cpp"
    exe=WORK/mode
    flags="-std=c++20 -O3 -Wall -Wextra -Werror".split()
    subprocess.run(["g++",*flags,src,"-o",exe],check=True)
    deps=subprocess.check_output(["g++",*flags,"-MM",src],text=True).replace("\\\n"," ").split()[1:]
    files=[Path(p) for p in deps]+[Path(__file__).relative_to(Path.cwd()),WORK/"sources.json"]
    manifest=json.loads((WORK/"sources.json").read_text())
    tasks=[]
    for g in sorted(manifest,key=lambda x:-manifest[x]["nodes"]):
        sources=[str(x["source"]) for x in manifest[g]["selected"]]
        if mode=="build":
            sources=[",".join(sources)]+sources
        lanes={"soc-LiveJournal1":9,"soc-Pokec":5,"wiki-Talk":3}.get(g,1)
        for i in range(min(lanes,len(sources))):
            tasks.append((g,i,sources[i::lanes]))
    folder=WORK/(mode+"-runs")
    folder.mkdir(exist_ok=True)
    frozen=dict(flags=flags,compiler=subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(),
                threads=1,workers=len(cores),limit_gib=8,seed=61403,rounds=5,binary=digest(exe),
                sources={str(p.resolve().relative_to(Path.cwd())):digest(p) for p in files},tasks=tasks)
    (folder/"protocol.json").write_text(json.dumps(frozen,indent=2)+"\n")
    def worker(cpu,groups):
        for g,i,ids in groups:
            with (folder/f"{g}-{i}.tsv").open("w") as f:
                subprocess.run(["taskset","-c",str(cpu),"prlimit","--as=8589934592","--",exe,
                                str(manifest[g]["nodes"]),f"dataset/prepared/{g}.edges",*ids],stdout=f,check=True)
            print(g,i,"ok",flush=True)
    with ThreadPoolExecutor(len(cores)) as pool:
        list(pool.map(worker,cores,[tasks[i::len(cores)] for i in range(len(cores))]))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["build","query"])
    p.add_argument("cores",nargs="+",type=int)
    args=p.parse_args()
    run(args.mode,args.cores)
