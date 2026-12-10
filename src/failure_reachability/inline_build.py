"""Compare native emission, conversion per source, and original Direct-Rank construction."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import os
from pathlib import Path
from statistics import median
import subprocess

from review_eval import FLAGS, ROOT, MEMORY, digest, records

HERE = Path("src/failure_reachability")
BASE = Path("cache/failure-reachability")
CASES = {
    "email-1": ("email-Eu-core", "break-even/curves/email-Eu-core/group-1"),
    "email-2": ("email-Eu-core", "break-even/curves/email-Eu-core/group-2"),
    "google": ("web-Google", "break-even/curves/web-Google/group-1"),
    "patents": ("cit-Patents", "break-even/curves/cit-Patents/group-1"),
    "berkstan": ("web-BerkStan", "showcase/cross/web-BerkStan/group-1"),
    "wiki": ("wiki-Talk", "showcase/cross/wiki-Talk/group-1"),
    "wiki-active": ("wiki-Talk", "showcase/cross/wiki-active-support/wiki-Talk/group-1"),
    "livejournal": ("soc-LiveJournal1", "showcase/cross/soc-LiveJournal1/group-1"),
    "pokec": ("soc-Pokec", "showcase/cross/soc-Pokec/group-1"),
}


def write(path, rows):
    with path.open("w", newline="") as f:
        writer=csv.DictWriter(f, fieldnames=rows[0], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def measure(case, cpu, work, summarize_only):
    graph, source_dir=CASES[case]
    edges=Path("dataset/prepared") / (graph+".edges")
    meta=json.loads(Path(f"dataset/frozen/{graph}.json").read_text())
    sources=BASE/source_dir/"sources.txt"
    if digest(edges)!=meta["edges_sha256"]:
        raise ValueError(f"{graph}: frozen graph mismatch")
    result=work/(case+".tsv")
    cmd=["taskset","-c",str(cpu),"prlimit",f"--as={MEMORY}","--",work/"build",
         str(meta["nodes"]),edges,sources,result]
    if not summarize_only:
        subprocess.run(cmd, check=True, timeout=1800)
    rows=records(result)
    methods=("fixed","convert","native")
    assert len(rows)==18 and {(r["method"],int(r["round"])) for r in rows}=={
        (m,i) for i in range(-1,5) for m in methods}
    diag={r["method"]:r for r in rows if r["round"]=="-1"}
    for field in ("digest","intervals","slots","directory_B","singletons","long_records"):
        assert len({r[field] for r in diag.values()})==1
    assert diag["native"]["index_B"]==diag["convert"]["index_B"]
    times={m:{int(r["round"]):int(r["build_ns"]) for r in rows if r["method"]==m and r["round"]!="-1"} for m in methods}
    ident=dict(graph=graph,cohort=case,sources=len(sources.read_text().split()))
    summary=dict(**ident,**{k:diag["fixed"][k] for k in ("slots","directory_B","intervals","singletons","long_records")})
    for method in methods:
        summary[method+"_B"]=int(diag[method]["index_B"])
        summary[method+"_ms"]=round(median(times[method].values())/1e6, 4)
        summary[method+"_peak_kib"]=max(int(r["peak_kib"]) for r in rows if r["method"]==method and r["round"]!="-1")
    for ref in ("fixed","convert"):
        ratios=[times["native"][i]/times[ref][i] for i in range(5)]
        for name,stat in (("median",median),("min",min),("max",max)):
            summary[f"native_over_{ref}_{name}"]=round(stat(ratios),4)
    return (summary,[dict(**r,**ident) for r in rows],
            dict(case=case,cpu=cpu,graph_sha256=meta["edges_sha256"],sources_sha256=digest(sources),timing_sha256=digest(result)))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpus",nargs="+",required=True,type=int)
    parser.add_argument("--work",type=Path,default=BASE/"inline/build")
    parser.add_argument("--out",type=Path,default=Path("output/failure-reachability/inline"))
    parser.add_argument("--summarize-only", action="store_true", help="aggregate verified raw timings in the existing work directory")
    args=parser.parse_args()
    cpus=args.cpus
    if not set(cpus)<=os.sched_getaffinity(0) or len({Path(f"/sys/devices/system/cpu/cpu{i}/topology/thread_siblings_list").read_text() for i in cpus})!=len(cpus):
        parser.error("select distinct available physical cores")
    work=ROOT/args.work
    out=ROOT/args.out
    previous=None
    if args.summarize_only:
        previous=json.loads((out/"construction.json").read_text())
        if digest(work/"build")!=previous["binary"]:
            raise ValueError("timing binary differs from the measured run")
    else:
        work.mkdir(parents=True)
        subprocess.run(["g++",*FLAGS,HERE/"inline_build.cpp","-o",work/"build"],check=True)
    cases=["pokec","livejournal","email-1","email-2","wiki-active","patents","berkstan","wiki","google"]
    def lane(idx):
        return [measure(case,cpus[idx],work,args.summarize_only) for case in cases[idx::len(cpus)]]
    with ThreadPoolExecutor(max_workers=len(cpus)) as pool:
        results=[r for group in pool.map(lane,range(len(cpus))) for r in group]
    if previous and previous["cases"]!=[r[2] for r in results]:
        raise ValueError("graph, source, measured core, or raw timing file differs from the measurement")
    out.mkdir(exist_ok=True,parents=True)
    write(out/"construction.tsv",[r[0] for r in results])
    write(out/"construction-rounds.tsv",[row for r in results for row in r[1]])
    files=[HERE/f for f in ("inline_build.cpp","inline_build.py","inline_records.hpp","rank.hpp","compact.hpp","algorithm.hpp")] + [Path("src/benchmark/graph.hpp")]
    info=dict(cases=[r[2] for r in results],files={str(p):digest(p) for p in files},binary=digest(work/"build"),
              flags=FLAGS,memory_B=MEMORY,table_sha256={p.name:digest(p) for p in (out/"construction.tsv",out/"construction-rounds.tsv")})
    driver_path=str(HERE/"inline_build.py")
    info["measurement_driver_sha256"]=(previous.get("measurement_driver_sha256",
        previous["files"][driver_path]) if previous else info["files"][driver_path])
    (out/"construction.json").write_text(json.dumps(info,indent=2)+"\n")


if __name__=="__main__":
    main()
