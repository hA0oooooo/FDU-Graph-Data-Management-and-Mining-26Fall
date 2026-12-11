"""Freeze and verify paired, cold single-source builds with one fixed sparse-ball budget."""
import argparse
from array import array
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import itertools
import json
import os
from pathlib import Path
import random
from statistics import geometric_mean, median
import subprocess

HERE = Path("src/failure_reachability")
BASE = Path("output/failure-reachability")
OUT = BASE / "bounded-build"
WORK = Path("cache/failure-reachability/bounded-build")
HISTORY = BASE / "selection/inputs.json"
FLAGS = ["-O3", "-std=c++20", "-Wall", "-Wextra", "-Werror"]
METHODS = ("candidate", "direct", "support", "subtree")
PRESSURE = {"cit-Patents":1691970, "wiki-Talk":158973}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")


def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f, delimiter="\t"))


def table(path, records):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=records[0], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def source_dependencies():
    paths = [HERE / "bounded_build.py", HERE / "bounded_build.cpp", HERE / "sparse_build.hpp",
             HERE / "rank.hpp", HERE / "replacement_layout.hpp", HERE / "compact.hpp", HERE / "algorithm.hpp",
             Path("src/benchmark/graph.hpp")]
    paths += [Path("src/baselines/failure") / name for name in
              ("subtree.hpp", "support_repair.hpp", "replacement.hpp")]
    return {str(p):digest(p) for p in paths}


def freeze(out):
    old = json.loads(HISTORY.read_text())
    book = dict(seed=512419, query_seed=512421, hops=6, min_nodes=65536, max_arcs=256, rounds=5,
                requests=48, hot_replays=128, byte_limit=8*1024**3, prior_pool_sha256=digest(HISTORY),
                source_sha256=source_dependencies(), compiler_flags=FLAGS, graphs={},
                gate=dict(min_confirm_local_sources=3, min_confirm_local_graphs=2, median_local_ratio_max=.5,
                          each_confirmation_graph_ratio_max=1.1, each_fallback_graph_ratio_max=1.1))
    for split in ("development", "confirmation"):
        for graph in old[split]:
            spec = old["graphs"][graph]
            edges = Path(f"dataset/prepared/{graph}.edges")
            if digest(edges) != spec["edges_sha256"]:
                raise ValueError(f"canonical graph mismatch in {graph}")
            degrees = array("I",[0]) * spec["nodes"]
            with edges.open("rb") as f:
                for line in f:
                    degrees[int(line.split(maxsplit=1)[0])] += 1
            excluded = set(spec["exclusions"]) | {r["source"] for r in spec["selected"]}
            rng = random.Random(book["seed"])
            chosen = {}
            for layer in ("low","high"):
                chosen[next(r["source"] for r in spec["selected"] if r["layer"]==layer)] = "previous"
                found = 0
                while found < 2:
                    v = rng.randrange(len(degrees))
                    if v in excluded or not degrees[v] or (degrees[v]<=spec["median_degree"])!=(layer=="low"):
                        continue
                    chosen[v] = "new"
                    excluded.add(v)
                    found += 1
            if graph in PRESSURE:
                chosen.setdefault(PRESSURE[graph],"previous")
            entries = [dict(source=v, cohort=c, degree=degrees[v], layer="low" if degrees[v]<=spec["median_degree"] else "high",
                            named_case=PRESSURE.get(graph)==v) for v,c in chosen.items()]
            book["graphs"][graph] = dict(stage=split, nodes=spec["nodes"], edges_sha256=spec["edges_sha256"], selected=entries)
    out.mkdir(exist_ok=True, parents=True)
    with (out/"inputs.json").open("x") as f:
        json.dump(book,f,indent=2)
        f.write("\n")


def commands(book, work, cpus):
    if len({Path(f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list").read_text() for c in cpus})!=len(cpus) or not set(cpus)<=os.sched_getaffinity(0):
        raise ValueError("select distinct allowed physical cores")
    if book["source_sha256"]!=source_dependencies():
        raise ValueError("measured sources differ from frozen version")
    work.mkdir(exist_ok=True,parents=True)
    binary = work/"bench"
    subprocess.run(["g++",*FLAGS,HERE/"bounded_build.cpp","-o",binary],check=True)
    def run(core,graph):
        spec = book["graphs"][graph]
        edges = Path(f"dataset/prepared/{graph}.edges")
        if digest(edges)!=spec["edges_sha256"]:
            raise ValueError("graph digest "+graph)
        dest = work/graph
        dest.mkdir(exist_ok=True)
        command = ["taskset","-c",str(core),"prlimit",f"--as={book['byte_limit']}","--",binary,
                   str(spec["nodes"]),edges,dest, *(str(r["source"]) for r in spec["selected"])]
        with (dest/"measurements.tsv").open("w") as f:
            subprocess.run(command,check=True,stdout=f)
    for phase in ("development","confirmation"):
        graphs = [g for g,s in book["graphs"].items() if s["stage"]==phase]
        with ThreadPoolExecutor(max_workers=len(cpus)) as ex:
            def lane(i):
                for g in graphs[i::len(cpus)]:
                    run(cpus[i],g)
            for future in [ex.submit(lane,i) for i in range(len(cpus))]:
                future.result()


def summarize(book, raw):
    timed=[]
    diag=[]
    for graph,spec in book["graphs"].items():
        for entry in spec["selected"]:
            source = entry["source"]
            here = [r for r in raw if r["graph"]==graph and int(r["source"])==source]
            checks = [r for r in here if r["method"]=="validation"]
            times = {(r["method"],int(r["round"])):r for r in here if int(r["round"])>=0}
            if len(checks)!=1 or len(here)!=21 or set(times)!=set(itertools.product(METHODS,range(5))) or len({r["index_B"] for r in here})!=1 or {int(r["oracle_requests"]) for r in here}!={48}:
                raise ValueError(f"incomplete or inconsistent measurements for {graph}/{source}")
            d=checks[0]
            if int(d["probe_arcs"])>256 or (int(d["local"]) and spec["nodes"]<65536):
                raise ValueError("invalid probe diagnostics")
            base = dict(graph=graph, stage=spec["stage"], **entry, reached=d["reached"],
                        local=int(d["local"]), route=("local" if int(d["local"]) else
                            "small-graph-bypass" if spec["nodes"]<book["min_nodes"] else "budget-fallback"), probe_arcs=d["probe_arcs"], probe_vertices=d["probe_vertices"],
                        probe_us=int(d["probe_ns"])/1e3, index_B=d["index_B"])
            def values(method,key):
                return [int(times[method,i][key]) for i in range(5)]
            def ratios(method,key):
                return [a/b for a,b in zip(values(method,key),values("direct",key))]
            for method in METHODS:
                ratios_b=ratios(method,"build_ns")
                timed.append(dict(**base,method=method,build_ms=median(values(method,"build_ns"))/1e6,
                    median_build_ratio=median(ratios_b),min_build_ratio=min(ratios_b),max_build_ratio=max(ratios_b),
                    hot_ns_per_query=median(values(method,"hot_ns"))/(48*128),median_hot_ratio=median(ratios(method,"hot_ns")),
                    median_initial_rss_KiB=median(values(method,"initial_rss_KiB")),median_peak_rss_KiB=median(values(method,"peak_rss_KiB"))))
            diag.append(next(r for r in reversed(timed) if r["method"]=="candidate"))
    if len(raw)!=21*len(diag):
        raise ValueError("unexpected sources")
    new=[r for r in diag if r["stage"]=="confirmation" and r["cohort"]=="new"]
    locals_=[r for r in new if r["local"]]
    def by_graph(group,metric):
        return {g:geometric_mean(r[metric] for r in group if r["graph"]==g) for g in sorted({r["graph"] for r in group})}
    all_ratios=by_graph(new,"median_build_ratio")
    fallback=by_graph([r for r in new if r["route"]=="budget-fallback"],"median_build_ratio")
    local_ratio=median(r["median_build_ratio"] for r in locals_) if locals_ else None
    gate=book["gate"]
    passed=bool(len(locals_)>=gate["min_confirm_local_sources"] and len({r["graph"] for r in locals_})>=gate["min_confirm_local_graphs"]
                and local_ratio<=gate["median_local_ratio_max"] and max(all_ratios.values())<=gate["each_confirmation_graph_ratio_max"]
                and all(v<=gate["each_fallback_graph_ratio_max"] for v in fallback.values()))
    result=dict(sources=len(diag),method_rounds=len(diag)*20,oracle_request_positions=len(diag)*48,
                new_confirmation_sources=len(new),new_confirmation_local_count=len(locals_),
                new_confirmation_local_graphs=sorted({r["graph"] for r in locals_}),
                new_confirmation_local_median_build_ratio=local_ratio,confirmation_build_ratio=all_ratios,
                confirmation_fallback_ratio=fallback,confirmation_hot_ratio=by_graph(new,"median_hot_ratio"),
                all_local_count=sum(r["local"] for r in diag),passed=passed)
    return timed,result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("freeze","run","verify"))
    p.add_argument("--out",type=Path,default=OUT)
    p.add_argument("--work",type=Path,default=WORK)
    p.add_argument("--cpus",nargs="+",type=int,default=[8,9,10])
    a=p.parse_args()
    if a.action=="freeze":
        freeze(a.out)
        return
    book=json.loads((a.out/"inputs.json").read_text())
    if digest(HISTORY)!=book["prior_pool_sha256"]:
        raise ValueError("historical exclusion pool mismatch")
    if a.action=="run":
        commands(book,a.work,a.cpus)
        raw=[]
        request_hashes={}
        for graph,spec in book["graphs"].items():
            dest=a.work/graph
            raw.extend(dict(graph=graph,**r) for r in rows(dest/"measurements.tsv"))
            request_hashes[graph]={str(s["source"]):digest(dest/f"{s['source']}.tsv") for s in spec["selected"]}
        table(a.out/"rounds.tsv",raw)
        save(a.out/"verification.json",dict(oracle_stream_sha256=request_hashes,
             binary_sha256=digest(a.work/"bench"),compiler=subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(),
             source_sha256=book["source_sha256"],flags=FLAGS,graph_workers=len(a.cpus),method_threads=1))
    raw=rows(a.out/"rounds.tsv")
    timed,decision=summarize(book,raw)
    if a.action=="run":
        table(a.out/"sources.tsv",timed)
        save(a.out/"decision.json",decision)
    elif (decision!=json.loads((a.out/"decision.json").read_text()) or
          [{k:str(v) for k,v in r.items()} for r in timed]!=rows(a.out/"sources.tsv")):
        raise ValueError("published results differ from paired rounds")
    print(json.dumps(decision,indent=2))

if __name__=="__main__":
    main()
