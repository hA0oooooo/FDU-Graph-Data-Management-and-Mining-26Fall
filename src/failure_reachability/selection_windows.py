"""Fit a frozen break-even threshold and evaluate it over disjoint paired windows."""
import argparse
from collections import defaultdict
import itertools
import json
import math
from pathlib import Path
from statistics import mean, median

from review_eval import digest, records
from selection_construction import save, table
from selection_inputs import OUT, WORK
from selection_run import labels

DEV=("email-Eu-core","web-Google")
TEST=("web-BerkStan","wiki-Talk")
PREFIX=(128,512,2048)
RELATIONS={"steady":tuple(zip(PREFIX,PREFIX)),
           "growth":((128,512),(512,2048)),
           "decline":((512,128),(2048,512))}
METHODS=("build","bidirectional","online-lru","grouped")
STRATEGIES=("always-build","always-bidirectional","always-online-lru","offline-grouped",
            "previous-count","announced-count","free-oracle")


def read_phase(graphs,work,book):
    traces,counts,all_rows={},[],[]
    for g in graphs:
        directory=work/g
        graph=book["graphs"][g]
        raw=records(directory/"window.tsv")
        all_rows.extend(dict(graph=g,**r) for r in raw)
        for s in labels(graph,True):
            seen=set()
            for f,period in itertools.product(range(2),repeat=2):
                path=directory/"requests"/f"{s}-{f}-{period}.tsv"
                stream=records(path)
                keys={(r["target"],r["k"],r["failed"]) for r in stream}
                assert len(keys)==len(stream) and not (keys & seen) and all(int(r["source"])==s for r in stream)
                assert all(int(r["k"])==2+2*(i%3) for i,r in enumerate(stream))
                seen.update(keys)
                support=[n for n in PREFIX if n<=len(stream)]
                counts.append(dict(graph=g,source=s,flow=f,period=period,available=len(stream),
                                   supports=",".join(map(str,support)) or "none",sha256=digest(path),
                                   flips=sum(r["original_yes"]!=r["deleted_yes"] for r in stream)))
                for n in support:
                    subset=[r for r in raw if (int(r["source"]),int(r["flow"]),int(r["window"]),int(r["queries"]))==
                            (s,f,period,n)]
                    cell={(r["method"],int(r["round"])):r for r in subset}
                    assert len(cell)==len(subset)==20 and set(cell)==set(itertools.product(METHODS,range(5)))
                    traces[g,s,f,period,n]=cell
        assert len(raw)==20*sum(key[0]==g for key in traces)
    return traces,counts,all_rows


def cost(rec):
    return int(rec["build_ns"])+int(rec["query_ns"])


def score_fixed(traces,variants):
    ref="bidirectional"
    outputs={}
    for method in variants:
        by_graph=defaultdict(list)
        for (g,s,f,p,n),cell in traces.items():
            if p==0 and f==0:
                by_graph[g].append(median(cost(cell[method,i])/cost(cell[ref,i]) for i in range(5)))
        outputs[method]=mean(mean(x) for x in by_graph.values())
    return outputs


def train(work,out,book):
    traces,counts,_=read_phase(DEV,work,book)
    scores=score_fixed(traces,("build","bidirectional","online-lru"))
    online=min(("bidirectional","online-lru"),key=scores.__getitem__)
    # One pair of estimates per source. When pressure exists, give it the
    # same weight as natural traffic in that source's development estimate.
    by_source=defaultdict(list)
    for (g,s,f,p,n),cell in traces.items():
        if p or any((g,s,f,0,m) in traces for m in PREFIX if m>n):
            continue
        b=[cell["build",i] for i in range(5)]
        o=[cell[online,i] for i in range(5)]
        by_source[g,s].append((median(int(x["build_ns"])-int(y["build_ns"]) for x,y in zip(b,o)),
                   median((int(y["query_ns"])-int(x["query_ns"]))/n for x,y in zip(b,o))))
    estimates=[dict(graph=g,source=s,cost_ns=median(x[0] for x in samples),
                    savings_per_query_ns=median(x[1] for x in samples)) for (g,s),samples in by_source.items()]
    cost_ns=median(x["cost_ns"] for x in estimates)
    savings=median(x["savings_per_query_ns"] for x in estimates)
    threshold=max(0,math.ceil(cost_ns/savings)) if savings>0 else None
    proof=dict(online=online,fixed=min(scores,key=scores.__getitem__),threshold=threshold,
        fixed_dev_ratio=scores,cost_ns=cost_ns,savings_per_query_ns=savings,
        calibration=estimates,build_mode="direct",
        support="balanced k prefix, natural and witness pressure; hash-partition witness supply between windows",
        primary="natural workload with common support in both windows; witness pressure reported separately",
        retention_gate=dict(min_gain=.05,max_graph_loss=.10),
        development_input_sha256={f"{r['graph']}/{r['source']}-{r['flow']}-{r['period']}.tsv":r["sha256"] for r in counts},
        development_timing_sha256={g:digest(work/g/"window.tsv") for g in DEV})
    save(out/"window-rule.json",proof)
    print(json.dumps(proof,ensure_ascii=False),flush=True)


def assess(work,out,book):
    freeze=json.loads((out/"window-rule.json").read_text())
    online=freeze["online"]
    threshold=freeze["threshold"]
    fixed=freeze["fixed"]
    for g,h in freeze["development_timing_sha256"].items():
        assert digest(work/g/"window.tsv")==h
    data,support,rounds=read_phase(DEV+TEST,work,book)
    # Decision timing uses the calibrated ns-scale admission check measured
    # in the same binary and CPU. The component timings are actual, cold,
    # paired executions; different hints address the identical second prefix.
    decision_path=work/"decision-cost.tsv"
    admission=records(decision_path)
    samples={int(r["round"]):int(r["decision_ns"]) for r in admission}
    assert set(samples)==set(range(5))
    points=[]
    for g,f in itertools.product(TEST,range(2)):
        for relation,scenarios in RELATIONS.items():
            for prior,n in scenarios:
                for s in labels(book["graphs"][g],True):
                    if (g,s,f,0,prior) not in data or (g,s,f,1,n) not in data:
                        continue
                    first,second=data[g,s,f,0,prior],data[g,s,f,1,n]
                    def admit(size):
                        return "build" if threshold is not None and size>=threshold else online
                    for i in range(5):
                        for policy in STRATEGIES:
                            overhead=0
                            if policy.startswith("always-"):
                                a=b=policy[7:]
                            elif policy=="offline-grouped":
                                a=b="grouped"
                            else:
                                a=online
                                if policy=="free-oracle":
                                    b=min(("build",online),key=lambda m:cost(second[m,i]))
                                else:
                                    b=admit(prior if policy=="previous-count" else n)
                                    overhead=samples[i]
                            first_ns=cost(first[a,i])
                            build_ns=int(second[b,i]["build_ns"])
                            query_ns=int(second[b,i]["query_ns"])
                            winner=min(("build",online),key=lambda m:cost(second[m,i]))
                            oracle=cost(second[winner,i])
                            error=("unnecessary-build" if b=="build" else "missed-build") if (
                                policy in ("previous-count","announced-count") and b!=winner) else "none"
                            points.append(dict(graph=g,source=s,flow=f,relation=relation,previous=prior,
                                current=n,round=i,policy=policy,first_method=a,chosen=b,
                                decision_ns=overhead,build_ns=build_ns,query_ns=query_ns,
                                total_ns=overhead+build_ns+query_ns,both_windows_ns=first_ns+overhead+build_ns+query_ns,
                                over_oracle_ns=overhead+build_ns+query_ns-oracle,admission_error=error))
    if not points:
        raise RuntimeError("no supported confirmation windows")
    grouped=defaultdict(lambda:defaultdict(lambda:defaultdict(int)))
    worst=defaultdict(list)
    for r in points:
        key=(r["graph"],r["flow"],r["relation"],r["policy"])
        for metric in ("total_ns","both_windows_ns"):
            grouped[key][metric][r["round"]]+=r[metric]
        worst[key].append(r["over_oracle_ns"])
    effects=[]
    for (g,f,relation,policy),terms in grouped.items():
        base=grouped[g,f,relation,"always-"+fixed]
        ratio={k:median(terms[k][i]/base[k][i] for i in range(5)) for k in terms}
        subset=[r for r in points if (r["graph"],r["flow"],r["relation"],r["policy"])==(g,f,relation,policy)]
        effects.append(dict(graph=g,flow=f,relation=relation,policy=policy,
             cells=len(subset)//5,current_ratio=ratio["total_ns"],two_windows_ratio=ratio["both_windows_ns"],
             current_total_ms=median(terms["total_ns"].values())/1e6,
             worst_single_window_loss_ms=max(worst[g,f,relation,policy])/1e6))
    effect={}
    for g in TEST:
        active=[r for r in effects if r["graph"]==g and r["flow"]==0 and r["policy"]=="previous-count"]
        assert {r["relation"] for r in active}==set(RELATIONS)
        effect[g]=mean(r["current_ratio"] for r in active)
    decision=dict(frozen_fixed=fixed,online=online,threshold=threshold,natural_by_graph=effect,
                  natural_ratio=mean(effect.values()),promotion=mean(effect.values())<=.95 and max(effect.values())<=1.10,
                  decision_cost_ns_by_round=samples,decision_cost_sha256=digest(decision_path),
                  window_pairs=sum(r["policy"]=="previous-count" and r["round"]==0 for r in points),
                  missing_prefixes=sum(r["available"]<2048 for r in support))
    errors=[]
    for g,f,relation,policy in grouped:
        if policy not in ("previous-count","announced-count"): continue
        for cause in ("unnecessary-build","missed-build"):
            per_round=[sum(r["over_oracle_ns"]/1e6 for r in points if
               (r["graph"],r["flow"],r["relation"],r["policy"],r["round"],r["admission_error"])==
               (g,f,relation,policy,i,cause)) for i in range(5)]
            errors.append(dict(graph=g,flow=f,relation=relation,policy=policy,error=cause,
                               median_cumulative_loss_ms=median(per_round),max_cumulative_loss_ms=max(per_round)))
    table(out/"window-errors.tsv",errors)
    table(out/"window-rounds.tsv",rounds)
    table(out/"window-inputs.tsv",support)
    table(out/"window-decisions.tsv",points)
    table(out/"window.tsv",effects)
    save(out/"window-decision.json",decision)
    print(json.dumps(decision),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("train","assess"))
    p.add_argument("--work",type=Path,default=WORK)
    p.add_argument("--out",type=Path,default=OUT)
    args=p.parse_args()
    book=json.loads((args.out/"inputs.json").read_text())
    (train if args.action=="train" else assess)(args.work,args.out,book)
