"""Run and verify frozen-workload hotspot selection experiments."""
import argparse
import fcntl
import json
import math
import os
import platform
import statistics
import subprocess
from pathlib import Path

import demand_profile as dp
from coverage import query_split
from radius_benchmark import (ROOT, block_order, compile_measurement, digest, fit,
                              graph_inputs, json_file, measure, read_rows, save_rows)

BASE = "adaptive-demand"
METHODS = (BASE, "wide-static", "wide-fixed", "wide-joint", "bibfs")
PILOT = ("web-BerkStan", "wiki-Talk", "p2p-Gnutella31")
FIT_FILES = ("fit.tsv", "radii.tsv", "candidates.tsv", "validation.tsv",
             "actions.tsv", "diagnostics.tsv")
PHASES = ("discovery", "training", "probe", "replay", "validation")
PAIRS = 5
UNLIMITED = 2**64-1


def builds(binary, dest, method, source, common, work_budget, diagnostic=False):
    work, edges, n, hashes = source
    if method == "bibfs":
        return fit(binary, dest, common["graph"], source, method, common["budget_bpv"])
    phase = "joint-diagnostic" if diagnostic else "joint-fit"
    identity = dict(**common, inputs=hashes, work_budget=work_budget, diagnostic=diagnostic)
    receipt = dp.checked_process(binary, dest, [phase, method, str(n), edges, work, None,
                                 str(work_budget), str(n*common["budget_bpv"])], identity, FIT_FILES)
    raw = dp.read_one(dest / "fit.tsv")
    row = {k: (v if k == "stop" else float(v) if k.endswith("_s") else int(v))
           for k,v in raw.items()}
    assert row["index_bytes"] <= n*common["budget_bpv"]
    assert sum(row[p+"_scans"] for p in PHASES) == row["work_scans"] <= work_budget
    return dict(**row, build_peak_kib=int((dest / "peak_kib.txt").read_text()),
                config_sha256=digest(dest / "radii.tsv"), table_sha256=receipt["table_sha256"],
                candidate_sha256=digest(dest / "candidates.tsv"))


def comparisons(rows):
    by_key = {(r["graph"],r["stage"],r["budget_bpv"],r["pair"],r["method"]):r for r in rows}
    result = []
    configs = sorted({(r["graph"],r["stage"],r["budget_bpv"]) for r in rows})
    for graph, stage, budget in configs:
        for method, ref in (("wide-static",BASE),("wide-joint","wide-static"),
                            ("wide-joint","wide-fixed"),("wide-joint",BASE),
                            (BASE,"bibfs"),("wide-joint","bibfs")):
            for metric in ("mean_us","cost_batch_s","cost_1m_s","cost_1b_s"):
                changes = []
                for pair in range(1, PAIRS+1):
                    prefix = (graph,stage,budget,pair)
                    old,new = by_key[prefix+(ref,)][metric],by_key[prefix+(method,)][metric]
                    changes.append(100*(old-new)/old)
                result.append(dict(graph=graph,stage=stage,budget_bpv=budget,method=method,
                                   reference=ref,metric=metric,median_pct=statistics.median(changes),
                                   min_pct=min(changes),max_pct=max(changes),
                                   wins=sum(x>0 for x in changes)))
    return result


def add_costs(block):
    refs = {r["method"]:r for r in block}
    for row in block:
        b,t = row["build_s"],row["mean_us"]/1e6
        for name,count in (("batch",row["queries"]),("1m",10**6),("1b",10**9)):
            row[f"cost_{name}_s"] = b+count*t
        for method,label in ((BASE,"main"),("bibfs","bibfs")):
            ref = refs[method]
            delta = ref["mean_us"]/1e6-t
            row[f"break_even_{label}"] = (
                max(0, math.ceil((b-ref["build_s"])/delta)) if delta>0 else "NA")


def run(output, stage, cpu, memory):
    os.sched_setaffinity(0,{cpu})
    os.environ["KHOP_QUERY_REPEATS"] = "5"
    os.environ["KHOP_CANONICAL_EDGES"] = "1"
    dp.MEMORY = memory
    binary, cpp = compile_measurement()
    graphs = list(PILOT) if stage=="pilot" else [r["graph"] for r in
                 sorted(read_rows(ROOT/"dataset/graph_stats.tsv"), key=lambda r:int(r["edges"]))]
    inputs = {g:graph_inputs(g) for g in graphs}
    regimes = [("space",4),("work",4),("space",1),("space",2),("space",8)] if stage=="pilot" else [("space",4)]
    protocol = dict(stage=stage,graphs=graphs,inputs={g:s[3] for g,s in inputs.items()},
                    regimes=[list(x) for x in regimes],methods=list(METHODS),pairs=PAIRS,
                    cpu=cpu,threads=1,memory_gib=memory,warmup=1,repeats=5,
                    graph_loader="canonical-tab-separated",host=platform.node(),kernel=platform.release(),python=platform.python_version(),
                    commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                    binary_sha256=digest(binary),cpp_inputs=cpp,driver_sha256=digest(Path(__file__)))
    path = output/"protocol.json"
    if path.exists() and json.loads(path.read_text()) != protocol:
        raise ValueError("protocol changed")
    json_file(path,protocol)
    rows, action_rows, diagnostics, groups = [],[],[],[]
    caps = {}
    for graph,source in inputs.items():
        query_split(source)
        for regime,budget in regimes:
            for pair in range(1,PAIRS+1):
                block = []
                for position,method in enumerate(block_order(METHODS,pair),1):
                    common = dict(graph=graph,stage=regime,budget_bpv=budget,pair=pair,
                                  method=method,split="benchmark")
                    dest = output/"runs"/graph/f"{regime}-{budget}"/f"pair-{pair}"/method
                    work_budget = caps[graph,pair] if regime=="work" else UNLIMITED
                    built = builds(binary,dest/"fit",method,source,common,work_budget)
                    row, group = measure(binary,dest/"query",method,source,source[0]/"benchmark.tsv",
                                         dest/"fit",built,common)
                    if regime=="space" and budget==4 and method==BASE:
                        caps[graph,pair]=built["work_scans"]
                    row.update(position=position,work_budget=work_budget)
                    if method!="bibfs":
                        row["fit_receipt_sha256"]=digest(dest/"fit"/"receipt.json")
                        action_rows.extend(dict(**common,**a) for a in read_rows(dest/"fit"/"actions.tsv"))
                    row["query_receipt_sha256"]=digest(dest/"query"/"receipt.json")
                    block.append(row)
                    groups.extend(group)
                add_costs(block)
                rows.extend(block)
        if stage=="pilot":
            common = dict(graph=graph,stage="diagnostic",budget_bpv=4,pair=1,
                          method="wide-joint",split="train")
            dest = output/"diagnostic"/graph
            builds(binary,dest,"wide-joint",source,common,UNLIMITED,True)
            diagnostics.extend(dict(graph=graph,**r) for r in read_rows(dest/"diagnostics.tsv"))
        for name, table in (("main",rows),("comparison",comparisons(rows)),("actions",action_rows),
                            ("diagnostics",diagnostics),("query-groups",groups)):
            if table:
                save_rows(output/f"{name}.tsv",table)
        print(f"{graph}: {len(regimes)*PAIRS*len(METHODS)} verified deployments",flush=True)


def check_receipt(path, expected_hash=None):
    if expected_hash is not None and digest(path/"receipt.json")!=expected_hash:
        raise ValueError(f"receipt changed: {path}")
    receipt=json.loads((path/"receipt.json").read_text())
    for name,expected in receipt["files"].items():
        if digest(path/name)!=expected:
            raise ValueError(f"receipt file changed: {path/name}")
    return receipt


def verify(output, receipts):
    protocol=json.loads((output/"protocol.json").read_text())
    graph_names = {r["graph"] for r in read_rows(ROOT/"dataset/graph_stats.tsv")}
    assert set(protocol["graphs"])==(set(PILOT) if protocol["stage"]=="pilot" else graph_names)
    assert protocol["methods"]==list(METHODS) and protocol["pairs"]==PAIRS
    needed={(g,s,b,p,m) for g in protocol["graphs"] for s,b in protocol["regimes"]
            for p in range(1,PAIRS+1) for m in METHODS}
    truths={}
    for graph in protocol["graphs"]:
        work=ROOT/"dataset/workloads"/graph
        hashes=protocol["inputs"][graph]
        manifest=json.loads((work/"manifest.json").read_text())
        assert hashes["graph_sha256"]==manifest["graph_sha256"]
        for split in ("train","validation","benchmark"):
            assert digest(work/f"{split}.tsv")==hashes[split]
        truths[graph],_=query_split((work,None,None,None))
    rows=read_rows(output/"main.tsv")
    blocks={}
    for row in rows:
        for field in ("budget_bpv","pair","position","queries","nodes","index_bytes","batch_ns","work_budget"):
            row[field]=int(row[field])
        for field in ("mean_us","build_s","cost_batch_s","cost_1m_s","cost_1b_s"):
            row[field]=float(row[field])
        g,s,b,p,m=(row[k] for k in ("graph","stage","budget_bpv","pair","method"))
        needed.remove((g,s,b,p,m))
        assert row["position"]==1+block_order(METHODS,p).index(m)
        assert row["mismatches"]=="0" and row["queries"]==len(truths[g])
        assert row["index_bytes"]<=b*row["nodes"]
        assert row["mean_us"]==row["batch_ns"]/row["queries"]/1000
        assert row["query_sha256"]==protocol["inputs"][g]["benchmark"]
        assert row["graph_sha256"]==protocol["inputs"][g]["graph_sha256"]
        if m!="bibfs":
            assert sum(int(row[k+"_scans"]) for k in PHASES)==int(row["work_scans"])<=row["work_budget"]
        if receipts:
            path=ROOT/row["raw_path"]
            query=check_receipt(path,row["query_receipt_sha256"])
            assert query["table_sha256"]==row["table_sha256"]
            assert query["identity"]["query"]==row["query_sha256"]
            assert [r["yes"] for r in read_rows(path/"answers.tsv")]==truths[g]
            assert int(dp.read_one(path/"query.tsv")["batch_ns"])==row["batch_ns"]
            if m!="bibfs":
                fit_receipt=check_receipt(path.parent/"fit",row["fit_receipt_sha256"])
                assert fit_receipt["table_sha256"]==row["table_sha256"]
                fitted=dp.read_one(path.parent/"fit"/"fit.tsv")
                assert all(str(row[k])==v or k.endswith("_s") and float(row[k])==float(v)
                           for k,v in fitted.items())
        blocks.setdefault((g,s,b,p),[]).append(row)
    assert not needed
    caps={(g,p):int(next(r for r in block if r["method"]==BASE)["work_scans"])
          for (g,s,b,p),block in blocks.items() if (s,b)==("space",4)}
    for (g,s,b,p),block in blocks.items():
        expected=[tuple(r[k] for k in ("cost_batch_s","cost_1m_s","cost_1b_s",
                                        "break_even_main","break_even_bibfs")) for r in block]
        add_costs(block)
        for r,values in zip(block,expected):
            assert tuple(str(r[k]) for k in ("cost_batch_s","cost_1m_s","cost_1b_s",
                                              "break_even_main","break_even_bibfs"))==tuple(map(str,values))
            assert r["work_budget"]==(caps[g,p] if s=="work" else UNLIMITED)
    assert [{k:str(v) for k,v in r.items()} for r in comparisons(rows)]==read_rows(output/"comparison.tsv")
    print(f"Verified {len(rows)} deployments and {sum(r['queries'] for r in rows)} query decisions",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--stage",choices=("pilot","full"),default="pilot")
    parser.add_argument("--cpu",type=int,default=min(os.sched_getaffinity(0)))
    parser.add_argument("--memory-gib",type=int,default=48)
    parser.add_argument("--verify",action="store_true")
    parser.add_argument("--receipts",action="store_true")
    args=parser.parse_args()
    output=args.output.resolve()
    if args.verify:
        verify(output,args.receipts)
    else:
        output.mkdir(parents=True,exist_ok=True)
        with (output/".run.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
            run(output,args.stage,args.cpu,args.memory_gib)
