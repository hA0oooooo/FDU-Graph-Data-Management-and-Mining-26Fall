"""Freeze and assess construction choices with source-level paired timings."""
import argparse
from collections import defaultdict
import csv
import itertools
import json
import math
from pathlib import Path
from statistics import mean, median, quantiles

from review_eval import digest, records
from selection_inputs import CONFIRMATION, DEVELOPMENT, OUT, WORK

METHODS=("direct","support","subtree")


def save(path,value):
    path.write_text(json.dumps(value,indent=2,allow_nan=False)+"\n")


def table(path,rows):
    with path.open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),delimiter="\t",lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def rows_for(graphs, book, work, variants):
    all_rows=[]
    points={}
    for graph in graphs:
        data=records(work/graph/"construction.tsv")
        all_rows.extend(dict(graph=graph,**r) for r in data)
        sources=set(int(x["source"]) for x in data)
        if sources!={r["source"] for r in book["graphs"][graph]["selected"]}:
            raise ValueError(f"incomplete cohort {graph}")
        for src in book["graphs"][graph]["selected"]:
            v=src["source"]
            rows=[r for r in data if int(r["source"])==v]
            setup=[r for r in rows if r["round"]=="-1"]
            if (len(setup)!=3 or len({r["signature"] for r in setup})!=1 or
                len({r["index_B"] for r in rows})!=1 or len({r["reached"] for r in setup})!=1):
                raise ValueError(f"different normalized records: {graph} source {v}")
            times={(int(r["variant"]),int(r["round"])):int(r["wall_ns"]) for r in rows if r["round"]!="-1"}
            if len(rows)!=3+5*variants or set(times)!=set(itertools.product(range(variants),range(5))):
                raise ValueError(f"missing or repeated timing: {graph} source {v}")
            found=int(setup[0]["found"])
            for key in ("arcs","found","multi","truncated"):
                assert len({r[key] for r in setup})==1
            ratio=int(setup[0]["multi"])/found if found and setup[0]["truncated"]=="0" else None
            probe=median(int(r["probe_ns"]) for r in setup)
            stats={r["method"]:r for r in setup}
            points[graph,v]=dict(**src,ratio=ratio,probe=probe,times=times,stats=stats,
                                 arcs=int(setup[0]["arcs"]),truncated=int(setup[0]["truncated"]))
    return all_rows,points


def grouped(points):
    result=defaultdict(list)
    for (g,_),p in points.items():
        if p["degree"]: result[g].append(p)
    return result


def compare(points, numerator, denominator):
    return {g:math.exp(mean(math.log(median(numerator(p,i)/denominator(p,i) for i in range(5)))
                            for p in ps)) for g,ps in grouped(points).items()}


def t(p,variant,i):
    return p["times"][variant,i]


def fixed(points):
    return min(range(3),key=lambda m:mean(compare(points,lambda p,i:t(p,m,i),lambda p,i:t(p,0,i)).values()))


def feature(p,key):
    return p["degree"] if key=="degree" else p["ratio"]


def options(points,key,fallback):
    values=[feature(p,key) for a in grouped(points).values() for p in a if feature(p,key) is not None]
    if len(values)<8: return []
    ps=[p for a in grouped(points).values() for p in a]
    return [dict(feature=key,threshold=cut,lower=below,upper=1-below,fallback=fallback)
            for cut in sorted(set(quantiles(values,n=4,method="inclusive")))
            if sum(v<=cut for v in values)>=4 and sum(v>cut for v in values)>=4
            for below in (0,1) if sum(choose(p,dict(feature=key,threshold=cut,lower=below,
                upper=1-below,fallback=fallback))!=fallback for p in ps)>=1]


def choose(p,rule):
    val=feature(p,rule["feature"])
    return rule["fallback"] if val is None else rule["lower"] if val<=rule["threshold"] else rule["upper"]


def estimate(rule,p,i):
    return t(p,choose(p,rule),i)+(p["probe"] if rule["feature"]=="ratio" else 0)


def estimate_rule(points,key):
    f=fixed(points)
    rules=options(points,key,f)
    if not rules: return None
    return min(rules,key=lambda r:mean(compare(points,lambda p,i:estimate(r,p,i),lambda p,i:t(p,f,i)).values()))


def train(book,work,out):
    rows,points=rows_for(DEVELOPMENT,book,work,3)
    const=fixed(points)
    def oracle(p,i): return min(t(p,m,i) for m in range(3))
    oracle_means=compare(points,oracle,lambda p,i:t(p,const,i))
    gap=1-mean(oracle_means.values())
    rules=[]
    folds=[]
    if gap>=0.05:
        for key in ("degree","ratio"):
            for held in DEVELOPMENT:
                fit={k:v for k,v in points.items() if k[0]!=held}
                test={k:v for k,v in points.items() if k[0]==held}
                rule=estimate_rule(fit,key)
                f=fixed(fit)
                ratio=compare(test,(lambda p,i:estimate(rule,p,i)) if rule else (lambda p,i:t(p,f,i)),
                              lambda p,i:t(p,f,i))[held]
                folds.append(dict(feature=key,graph=held,ratio=ratio,rule=rule))
            r=estimate_rule(points,key)
            if r: rules.append(r)
    chosen=min(("degree","ratio"),key=lambda key:mean(f["ratio"] for f in folds if f["feature"]==key)) if rules else None
    if chosen and all(r["feature"]!=chosen for r in rules):
        chosen=rules[0]["feature"]
    freeze=dict(fixed=METHODS[const],fixed_id=const,free_oracle_by_graph=oracle_means,
                free_oracle_gain=gap,stop_fitting=gap<.05,folds=folds,rules=rules,candidate=chosen,
                development_tables={g:digest(work/g/"construction.tsv") for g in DEVELOPMENT},
                candidate_cost="ratio uses median probe cost from three diagnostic children on each development source",
                gate=dict(min_gain=.05,min_graph_wins=2,max_graph_loss=.10))
    save(out/"construction-rule.json",freeze)
    (work/"rules.tsv").write_text("".join(" ".join(str(r[k]) for k in ("feature","threshold","lower","upper","fallback"))+"\n" for r in rules))
    print("construction frozen", freeze["fixed"], "free oracle gain", gap, "candidate",chosen,flush=True)


def evaluate(book,work,out):
    freeze=json.loads((out/"construction-rule.json").read_text())
    const=freeze["fixed_id"]
    for g,sha in freeze["development_tables"].items():
        assert digest(work/g/"construction.tsv")==sha
    dev_rows,dev=rows_for(DEVELOPMENT,book,work,3)
    rules=freeze["rules"]
    test_rows,test=rows_for(CONFIRMATION,book,work,3+len(rules))
    indexes=dict(zip([*METHODS,*(r["feature"] for r in rules)],range(3+len(rules))))
    effects=[]
    details=[]
    for stage,points,variants in (("development",dev,METHODS),("confirmation",test,indexes)):
        for g,pool in grouped(points).items():
            for label in (*variants,"free-oracle"):
                var=indexes.get(label)
                pair=lambda p,i: t(p,var,i) if var is not None else min(t(p,m,i) for m in range(3))
                source_ratios=[]
                for p in pool:
                    ratios=[pair(p,i)/t(p,const,i) for i in range(5)]
                    ratio=median(ratios)
                    source_ratios.append(ratio)
                    regret=median((pair(p,i)-min(t(p,m,i) for m in range(3)))/1e6 for i in range(5))
                    note=p["stats"]["support"]
                    details.append(dict(stage=stage,graph=g,source=p["source"],layer=p["layer"],degree=p["degree"],
                        probe_ratio=p["ratio"] if p["ratio"] is not None else "NA",probe_arcs=p["arcs"],
                        probe_truncated=p["truncated"],strategy=label,paired_ratio=ratio,round_min=min(ratios),
                        round_max=max(ratios),median_ms=median(pair(p,i) for i in range(5))/1e6,regret_ms=regret,
                        index_B=note["index_B"],reached=note["reached"],affected=note["affected"],
                        tight_edges=note["tight_edges"],support_scans=note["support_scans"],
                        boundary=note["boundary"],repair=note["repair"],
                        direct_scans=p["stats"]["direct"]["direct_scans"]))
                effects.append(dict(stage=stage,graph=g,strategy=label,sources=len(pool),
                    geometric_ratio=math.exp(mean(map(math.log,source_ratios))),
                    within_source_wins=sum(r<1 for r in source_ratios),worst_source=max(source_ratios)))
    def field(label):
        return [e["geometric_ratio"] for e in effects if e["stage"]=="confirmation" and e["strategy"]==label]
    candidate=freeze["candidate"]
    results=field(candidate)
    degree=field("degree")
    gate=bool(candidate=="ratio" and results and degree and mean(results)<=.95 and
              sum(r<1 for r in results)>=2 and max(results)<=1.1 and mean(results)<mean(degree))
    outcome=dict(candidate=candidate,fixed=freeze["fixed"],promotion=gate,
                 default_builder=freeze["fixed_id"] if gate else 0,
                 estimated_rule_scores={name:mean(field(name)) for name in (*indexes,"free-oracle")},
                 sources=len(test),positive_sources=sum(p["degree"]>0 for p in test.values()))
    table(out/"construction-rounds.tsv",dev_rows+test_rows)
    table(out/"construction-sources.tsv",details)
    table(out/"construction.tsv",effects)
    save(out/"construction-decision.json",outcome)
    print(json.dumps(outcome),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("train","evaluate"))
    parser.add_argument("--work",type=Path,default=WORK)
    parser.add_argument("--out",type=Path,default=OUT)
    args=parser.parse_args()
    book=json.loads((args.out/"inputs.json").read_text())
    (train if args.action=="train" else evaluate)(book,args.work,args.out)
