
"""Compare three exact builders on the frozen holdout sources at H=2,4,6."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import os
from pathlib import Path
from statistics import median
import subprocess

from bounded_build import FLAGS, digest, rows, save, table

HERE = Path("src/failure_reachability")
RESULTS = Path("output/failure-reachability")
OUT = RESULTS/"build-horizon"
WORK = Path("cache/failure-reachability/build-horizon")
HISTORICAL = RESULTS/"selection"
METHODS = ("direct-rank","support-repair","subtree-repair")
CAPS = (2,4,6)


def dependencies():
    src = HERE/"horizon_study.cpp"
    line = subprocess.check_output(["g++","-MM",*FLAGS,src],text=True).replace("\\\n"," ")
    paths = {Path(os.path.normpath(p)) for p in line.split(":",1)[1].split()}
    paths.update((HERE/"bounded_build.py",HERE/"horizon_study.py"))
    return {str(p):digest(p) for p in sorted(paths)}


def inputs():
    history = json.loads((HISTORICAL/"inputs.json").read_text())
    cases = {}
    for g in history["confirmation"]:
        prior = history["graphs"][g]
        cases[g] = dict(kind="file", nodes=prior["nodes"], sha256=prior["edges_sha256"],
                        sources=[s["source"] for s in prior["selected"] if s["degree"]])
    for pattern,width in product(("lateral","forward"),(192,768)):
        cases[f"{pattern}-{width}"] = dict(kind="layered",width=width,pattern=pattern,sources=[0])
    return dict(cases=cases,horizons=CAPS,rounds=5,sample_pairs_per_source_cap=12,oracle_seed=512443,
                byte_limit=8*1024**3,flags=FLAGS, source_sha256=dependencies(),
                source_pool_sha256=digest(HISTORICAL/"inputs.json"),
                prior_construction_rounds_sha256=digest(HISTORICAL/"construction-rounds.tsv"))


def measure(book,work,cpus):
    siblings = {Path(f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list").read_text() for c in cpus}
    if len(siblings)!=len(cpus) or not set(cpus)<=os.sched_getaffinity(0):
        raise ValueError("select distinct allowed physical cores")
    compiled = {path:sha for path,sha in book["source_sha256"].items() if not path.endswith(".py")}
    if any(digest(Path(path))!=sha for path,sha in compiled.items()):
        raise ValueError("compiled source differs from the frozen build")
    binary = work/"horizon_study"
    subprocess.run(["g++",*book["flags"],HERE/"horizon_study.cpp","-o",binary],check=True)
    def lane(cpu,group):
        recorded = {}
        for graph,spec in group:
            if spec["kind"]=="file":
                edges = Path(f"dataset/prepared/{graph}.edges")
                if digest(edges)!=spec["sha256"]:
                    raise ValueError(f"graph fingerprint mismatch: {graph}")
                size,path = spec["nodes"],edges
            else:
                size,path = spec["width"],spec["pattern"]
            raw = work/f"{graph}.tsv"
            cmd = ["taskset","-c",str(cpu),"prlimit",f"--as={book['byte_limit']}","--",
                   binary,spec["kind"],str(size),path,*map(str,spec["sources"])]
            with raw.open("w") as handle:
                subprocess.run(cmd,check=True,stdout=handle,timeout=3600)
            recorded[graph] = rows(raw)
            print(f"{graph}: {len(recorded[graph])} rows",flush=True)
        return recorded
    jobs = list(book["cases"].items())
    with ThreadPoolExecutor(max_workers=len(cpus)) as pool:
        futures = [pool.submit(lane,cpu,jobs[i::len(cpus)]) for i,cpu in enumerate(cpus)]
        measured = {g:raw for f in futures for g,raw in f.result().items()}
    return [dict(graph=g,**r) for g in book["cases"] for r in measured[g]],digest(binary)


def source_summary(book,raw):
    prior = {(r["graph"],int(r["source"])):r["signature"]
             for r in rows(HISTORICAL/"construction-rounds.tsv") if r["round"]=="-1" and r["method"]=="direct"}
    index = {(r["graph"],int(r["source"]),int(r["H"]),int(r["round"]),r["method"]):r for r in raw}
    expected = { (g,s,h,r,m) for g,spec in book["cases"].items()
                 for s,h,r,m in product(spec["sources"],CAPS,range(-1,5),METHODS)}
    expected.update((g,s,h,-2,"oracle") for g,spec in book["cases"].items()
                    for s,h in product(spec["sources"],CAPS))
    if len(index)!=len(raw) or set(index)!=expected:
        raise ValueError("missing or repeated measurement cells")
    summary = []
    for g,spec in book["cases"].items():
        for ordinal,s in enumerate(spec["sources"]):
            for h in CAPS:
                cell = {(r,m):index[g,s,h,r,m] for r,m in product(range(-1,5),METHODS)}
                diag = [cell[-1,m] for m in METHODS]
                check = index[g,s,h,-2,"oracle"]
                phases = ("prepare_ns","dag_ns","kernel_ns","encode_ns","reset_ns")
                if ({r["index_B"] for r in cell.values()}!={check["index_B"]}
                        or not 0<=int(diag[1]["ball_edges"])<=int(diag[0]["work_scans"])
                        or diag[1]["ball_edges"]!=diag[2]["ball_edges"]
                        or int(check["oracle_positions"])!=12*(h+1)
                        or any(sum(int(d[k]) for k in phases)>int(d["build_ns"]) for d in diag)
                        or any(int(r["peak_rss_KiB"])<int(r["initial_rss_KiB"]) or int(r["build_ns"])<=0
                               for (round_nr,_),r in cell.items() if round_nr>=0)):
                    raise ValueError(f"invalid records or coverage: {g}/{s}/{h}")
                if h==6 and spec["kind"]=="file" and check["record_digest"]!=prior[g,s]:
                    raise ValueError(f"H=6 certificate changed from the archived run: {g}/{s}")
                for round_nr,method in product(range(5),METHODS):
                    offset=ordinal+((CAPS.index(h)-ordinal)%len(CAPS))
                    position=int(cell[round_nr,method]["order"])
                    if METHODS[(offset+round_nr+position)%3]!=method:
                        raise ValueError("unexpected measurement order")
                time={m:[int(cell[r,m]["build_ns"]) for r in range(5)] for m in METHODS}
                direct,support,subtree=(time[m] for m in METHODS)
                diff=[s-d for s,d in zip(support,direct)]
                subtree_diff=[s-d for s,d in zip(subtree,direct)]
                record=dict(graph=g,kind=spec["kind"],source=s,H=h,reached=int(check["reached"]),
                            ball_edges=int(diag[1]["ball_edges"]),index_B=int(diag[0]["index_B"]))
                for i,m in enumerate(METHODS):
                    prefix=m.split("-")[0]
                    record[prefix+"_ms"]=median(time[m])/1e6
                    record[prefix+"_peak_KiB"]=median(int(cell[r,m]["peak_rss_KiB"]) for r in range(5))
                    for k in (*phases,"work_scans"):
                        record[prefix+"_"+k]=int(diag[i][k])
                    record[prefix+"_other_ns"]=int(diag[i]["build_ns"])-sum(int(diag[i][k]) for k in phases)
                record.update(support_pairs=int(diag[1]["affected_pairs"]),subtree_pairs=int(diag[2]["affected_pairs"]),
                              support_tight_edges=int(diag[1]["tight_edges"]),support_propagation_scans=int(diag[1]["propagation_scans"]),
                              support_boundary_scans=int(diag[1]["boundary_scans"]),support_repair_scans=int(diag[1]["repair_scans"]),
                              subtree_boundary_scans=int(diag[2]["boundary_scans"]),subtree_repair_scans=int(diag[2]["repair_scans"]),
                              support_minus_direct_ms=median(diff)/1e6,
                              support_over_direct=median(s/d for s,d in zip(support,direct)),
                              support_delta_min_ms=min(diff)/1e6,support_delta_max_ms=max(diff)/1e6,
                              subtree_minus_direct_ms=median(subtree_diff)/1e6,
                              subtree_over_direct=median(s/d for s,d in zip(subtree,direct)),
                              direct_wins_vs_support=sum(x>0 for x in diff),
                              direct_wins_vs_subtree=sum(x>0 for x in subtree_diff),
                              direct_wins_vs_both=sum(min(x,y)>0 for x,y in zip(diff,subtree_diff)),
                              oracle_positions=int(check["oracle_positions"]),oracle_flips=int(check["oracle_flips"]))
                summary.append(record)
    return summary


def analyze(book,results):
    rows_by_cell = {(r["graph"],r["source"],r["H"]):r for r in results}
    grouped = []
    changes = []
    for g,spec in book["cases"].items():
        for h in CAPS:
            group=[rows_by_cell[g,s,h] for s in spec["sources"]]
            grouped.append(dict(graph=g,H=h,sources=len(group),
                                median_delta_ms=median(r["support_minus_direct_ms"] for r in group),
                                median_support_over_direct=median(r["support_over_direct"] for r in group),
                                median_subtree_over_direct=median(r["subtree_over_direct"] for r in group),
                                direct_median_wins=sum(r["support_minus_direct_ms"]>0 for r in group),
                                tied_medians=sum(r["support_minus_direct_ms"]==0 for r in group),
                                direct_all_five=sum(r["direct_wins_vs_support"]==5 for r in group),
                                support_all_five=sum(r["support_delta_max_ms"]<0 for r in group),
                                direct_all_five_vs_both=sum(r["direct_wins_vs_both"]==5 for r in group)))
        for s in spec["sources"]:
            point=[rows_by_cell[g,s,h] for h in CAPS]
            lo,mid,hi=point
            real=spec["kind"]=="file"
            changed=(min(p["support_minus_direct_ms"] for p in point)<0<
                     max(p["support_minus_direct_ms"] for p in point))
            stable=any(p["support_delta_min_ms"]>0 for p in point) and any(p["support_delta_max_ms"]<0 for p in point)
            changes.append(dict(graph=g,source=s,real=real,delta_2_ms=lo["support_minus_direct_ms"],
                                delta_4_ms=mid["support_minus_direct_ms"],delta_6_ms=hi["support_minus_direct_ms"],
                                change_ms=hi["support_minus_direct_ms"]-lo["support_minus_direct_ms"],
                                reached_change=hi["reached"]-lo["reached"],rank_flip=changed,
                                all_rounds_flip=stable))
    real=[r for r in changes if r["real"]]
    real_order=sorted(real,key=lambda r:(r["change_ms"],r["graph"],r["source"]))
    report=dict(cells=len(results),method_rounds=len(results)*15,diagnostic_rows=len(results)*3, verification_rows=len(results),
                oracle_positions=sum(r["oracle_positions"] for r in results),
                oracle_flips=sum(r["oracle_flips"] for r in results),
                historical_h6_confirmed=len(real),real_sources=len(real),synthetic_cases=len(changes)-len(real),
                real_median_flips=sum(r["rank_flip"] for r in real),
                real_all_rounds_flips=sum(r["all_rounds_flip"] for r in real),
                source_changes=changes,largest_expansion=real_order[-1],largest_contraction=real_order[0])
    return grouped,report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("freeze","run","verify"))
    parser.add_argument("--out",type=Path,default=OUT)
    parser.add_argument("--work",type=Path,default=WORK)
    parser.add_argument("--cpus",nargs="+",type=int,default=[20,21,22])
    args=parser.parse_args()
    out=args.out
    manifest=out/"inputs.json"
    if args.action=="freeze":
        out.mkdir(parents=True,exist_ok=True)
        with manifest.open("x") as f:
            json.dump(inputs(),f,indent=2)
            f.write("\n")
        return
    book=json.loads(manifest.read_text())
    if (digest(HISTORICAL/"inputs.json")!=book["source_pool_sha256"] or
            digest(HISTORICAL/"construction-rounds.tsv")!=book["prior_construction_rounds_sha256"]):
        raise ValueError("historical cohort fingerprint mismatch")

    if args.action=="run":
        args.work.mkdir(parents=True,exist_ok=True)
        raw,binary=measure(book,args.work,args.cpus)
    else:
        raw=rows(out/"rounds.tsv")
    results=source_summary(book,raw)
    grouped,report=analyze(book,results)
    tables={"sources.tsv":results,"summary.tsv":grouped}
    if args.action=="run":
        table(out/"rounds.tsv",raw)
        for name,data in tables.items(): table(out/name,data)
        save(out/"verification.json",dict(report=report,binary_sha256=binary,
             compiler=subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(),
             workers=len(args.cpus),method_threads=1,analysis_sha256=digest(Path(__file__)),
             sha256={f:digest(out/f) for f in ("inputs.json","rounds.tsv",*tables)}))
    else:
        receipt=json.loads((out/"verification.json").read_text())
        if receipt["report"]!=report or any(digest(out/f)!=h for f,h in receipt["sha256"].items()):
            raise ValueError("horizon report or artifact fingerprint mismatch")
        for name,data in tables.items():
            if rows(out/name)!=[{k:str(v) for k,v in row.items()} for row in data]:
                raise ValueError(f"{name} differs from paired measurements")
    print(json.dumps({k:v for k,v in report.items() if k!="source_changes"},indent=2))


if __name__=="__main__":
    main()
