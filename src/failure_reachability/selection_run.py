"""Run per-graph paired jobs with frozen source IDs on separate physical cores."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess

from selection_inputs import CONFIRMATION, DEVELOPMENT, OUT, WORK
from review_eval import FLAGS, digest

HERE = Path("src/failure_reachability")
WINDOWS = ("email-Eu-core","web-Google","web-BerkStan","wiki-Talk")


def labels(spec, first_four):
    entries=spec["selected"]
    if not first_four:
        return [entry["source"] for entry in entries]
    return [row["source"] for layer in ("low","high")
            for row in [e for e in entries if e["layer"]==layer][:2]]


def execute(mode, graph, cpu, work, spec, rules, builder, source=None, shard=None):
    edges=Path(f"dataset/prepared/{graph}.edges")
    if digest(edges)!=spec["edges_sha256"]:
        raise ValueError(f"graph digest failed: {graph}")
    dest=work/graph
    dest.mkdir(exist_ok=True)
    given=labels(spec,mode!="construct") if source is None else [source]
    roots=dest/((mode+"-sources.txt") if source is None else f"window-source-{source}-{shard}.txt")
    roots.write_text("".join(f"{s}\n" for s in given))
    requests=dest/"requests"
    requests.mkdir(exist_ok=True)
    result=dest/(f"window-{source}-{shard}.tsv" if shard is not None else
                 f"window-{source}.tsv" if source is not None else
                 "construction.tsv" if mode=="construct" else "window.tsv")
    if mode!="generate" and result.exists():
        raise FileExistsError(result)
    args=[work/"selection",mode,str(spec["nodes"]),edges,roots]
    if mode=="construct":
        args += [result,rules]
    elif mode=="generate":
        args += [requests,"-"]
    else:
        args += [requests,result,str(builder)]
        if shard is not None: args.append(str(shard))
    subprocess.run(["taskset","-c",str(cpu),"prlimit","--as=8589934592","--",*args],
                   check=True,timeout=90*60)
    print(mode,graph,source if source is not None else "all sources","completed",flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("compile","construct","generate","window"))
    p.add_argument("--part",choices=("dev","test"),default="dev")
    p.add_argument("--cpus",type=int,nargs="+",default=[10,11,12])
    p.add_argument("--builder",type=int,choices=range(3),default=0)
    p.add_argument("--work",type=Path,default=WORK)
    p.add_argument("--inputs",type=Path,default=OUT/"inputs.json")
    p.add_argument("--rules",type=Path)
    p.add_argument("--graphs",nargs="+")
    p.add_argument("--per-source",action="store_true",help="split window timings across independent source lanes")
    p.add_argument("--shard-windows",action="store_true",help="schedule each workload and period independently")
    args=p.parse_args()
    if args.mode=="compile":
        args.work.mkdir(parents=True,exist_ok=True)
        subprocess.run(["g++",*FLAGS,HERE/"selection.cpp","-o",args.work/"selection"],check=True)
        return
    if (len(set(args.cpus))!=len(args.cpus) or not set(args.cpus)<=os.sched_getaffinity(0) or
        len({Path(f"/sys/devices/system/cpu/cpu{i}/topology/thread_siblings_list").read_text()
             for i in args.cpus})!=len(args.cpus)):
        p.error("select distinct allowed physical cores")
    cohort=DEVELOPMENT if args.part=="dev" else CONFIRMATION
    default=(cohort if args.mode=="construct" else
             tuple(g for g in WINDOWS if args.mode=="generate" or g in cohort))
    graphs=args.graphs or default
    if not set(graphs)<=set(default):
        p.error("graphs are outside the selected phase")
    if args.shard_windows: args.per_source=True
    if args.per_source and args.mode!="window": p.error("--per-source is for window timings")
    book=json.loads(args.inputs.read_text())
    rules=args.rules or args.work/"no-rules.tsv"
    if not args.rules:
        rules.touch()
    schedule=tuple(range(4)) if args.shard_windows else (None,)
    tasks=[(g,s,sh) for g in graphs for s in (labels(book["graphs"][g],True) if args.per_source else [None])
           for sh in schedule]
    with ThreadPoolExecutor(max_workers=len(args.cpus)) as pool:
        def run(core,subgroup):
            for graph,source,shard in subgroup:
                execute(args.mode,graph,core,args.work,book["graphs"][graph],rules,args.builder,source,shard)
        jobs=[pool.submit(run,cpu,tasks[i::len(args.cpus)]) for i,cpu in enumerate(args.cpus)]
        for job in jobs: job.result()
    if args.per_source:
        for graph in graphs:
            dest=args.work/graph
            with (dest/"window.tsv").open("x") as output:
                header_written=False
                for source in labels(book["graphs"][graph],True):
                    for sh in schedule:
                        name=f"window-{source}.tsv" if sh is None else f"window-{source}-{sh}.tsv"
                        with (dest/name).open() as rows:
                            header=next(rows)
                            if not header_written: output.write(header)
                            header_written=True
                            output.writelines(rows)


if __name__=="__main__":
    main()
