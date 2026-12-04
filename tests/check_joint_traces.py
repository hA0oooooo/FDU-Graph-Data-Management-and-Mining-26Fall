"""Check published Idea 3 action and mechanism records against local receipts."""
import argparse
from collections import defaultdict
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src/radius"))
from joint_benchmark import BASE, check_receipt, read_rows


KEYS=("graph","stage","budget_bpv","pair","method","split")


def records(path):
    return read_rows(path) if path.exists() else []


def verify(output):
    actual_actions,actual_diagnostics,actual_groups=[],[],[]
    for row in read_rows(output/"main.tsv"):
        common={k:row[k] for k in KEYS}
        query=ROOT/row["raw_path"]
        groups=records(query/"mechanism.tsv")
        assert len(groups)==9
        assert sum(int(g["queries"]) for g in groups)==int(row["queries"])
        actual_groups.extend(dict(**common,**item) for item in groups)
        if row["method"]=="bibfs":
            continue
        fit=query.parent/"fit"
        actions=records(fit/"actions.tsv")
        assert len(actions)==int(row["accepted_actions"])
        radii={}
        working_bytes=0
        prior_scans=0
        for ordinal,action in enumerate(actions,1):
            root,side=int(action["root"]),int(action["direction"])
            key=(root,side)
            old,new=(int(action[f"{x}_h"]) for x in ("old","new"))
            assert int(action["round"])==ordinal and old==radii.get(key,0)<new
            kind="expand" if old else "direction" if (root,1-side) in radii else "root"
            assert kind==action["action"]
            assert int(action["bytes_before"])==working_bytes
            working_bytes=int(action["bytes_after"])
            assert working_bytes<=int(row["nodes"])*int(row["budget_bpv"])
            scans=int(action["work_after"])
            assert prior_scans<=scans<=int(row["work_scans"])
            prior_scans=scans
            assert int(action["predicted_scans"])>0
            if action["replay_after"]!="NA":
                assert int(action["actual_saved"])==int(action["replay_before"])-int(action["replay_after"])
            else:
                assert action["actual_saved"]=="NA"
            radii[key]=new
        if row["method"]==BASE:
            assert int(row["pool_roots"])<=12 and int(row["replay_scans"])==0
        elif row["method"]=="wide-static":
            assert int(row["pool_roots"])<=48 and int(row["replay_scans"])==0
        else:
            assert int(row["pool_roots"])<=48 and len(actions)<=12
        actual_actions.extend(dict(**common,**item) for item in actions)
    diagnostic=output/"diagnostic"
    if diagnostic.exists():
        for graph in ("web-BerkStan","wiki-Talk","p2p-Gnutella31"):
            path=diagnostic/graph
            check_receipt(path)
            data=records(path/"diagnostics.tsv")
            ranks=defaultdict(list)
            for row in data:
                ranks[int(row["round"])].append(int(row["rank"]))
            assert set(ranks)<=set(range(1,4))
            assert all(r==list(range(1,len(r)+1)) and len(r)<=3 for r in ranks.values())
            actual_diagnostics.extend(dict(graph=graph,**row) for row in data)
    for label, actual in (("actions",actual_actions),("diagnostics",actual_diagnostics),
                          ("query-groups",actual_groups)):
        assert records(output/f"{label}.tsv")==actual,label
    matched=records(output/"matched-actions.tsv")
    if matched:
        assert len(matched)==12
        for row in matched:
            path=ROOT/row["raw_path"]
            receipt=check_receipt(path,row["receipt_sha256"])
            assert receipt["table_sha256"]==row["table_sha256"]
            for field in ("graph","method","split","config","graph_sha256","query"):
                assert receipt["identity"][field]==row[field]
            assert receipt["identity"]["matched_actions"]==int(row["matched_actions"])
            work=ROOT/"dataset/workloads"/row["graph"]/(row["split"]+".tsv")
            truth=[str(int(0<=int(q["d"])<=int(q["k"]))) for q in read_rows(work)]
            assert [q["yes"] for q in read_rows(path/"answers.tsv")]==truth
            query=read_rows(path/"query.tsv")[0]
            for field in ("queries","index_bytes","scans"):
                assert query[field]==row[field]
    scores=records(output/"action-scores.tsv")
    if scores:
        assert len(scores)==len(actual_diagnostics)
        diagnostics={(r["graph"],r["round"],r["rank"]):r for r in actual_diagnostics}
        for row in scores:
            expected=diagnostics[row["graph"],row["round"],row["rank"]]
            assert row["scans"]==expected["diagnostic_scans"]
            assert row["actual_saved"]==expected["actual_saved"]
            width=max(1,int(row["increment_bytes"]))
            assert float(row["predicted_per_byte"])==int(row["predicted_scans"])/width
            assert float(row["actual_per_byte"])==int(row["actual_saved"])/width
            check_receipt(ROOT/row["raw_path"],row["receipt_sha256"])
    print(f"Verified {len(actual_actions)} actions, {len(actual_groups)} query groups, "
          f"and {len(actual_diagnostics)} counterfactuals")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    verify(parser.parse_args().output.resolve())
