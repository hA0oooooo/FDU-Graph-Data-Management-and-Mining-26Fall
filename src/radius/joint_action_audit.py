"""Replay matched-length static and dynamic action prefixes without ranking times."""
import argparse
import os
from pathlib import Path

import demand_profile as dp
from joint_benchmark import PILOT
from radius_benchmark import (ROOT, compile_measurement, digest, graph_inputs, read_rows,
                              save_rows)


def replay(binary, dest, config, source, identity):
    work,edges,n,hashes=source
    split,method=identity["split"],identity["method"]
    identity.update(config=digest(config),graph_sha256=hashes["graph_sha256"],query=hashes[split])
    receipt=dp.checked_process(binary,dest,
        ["measure-eval",method,str(n),edges,work/f"{split}.tsv",None,config,str(4*n)],
        identity,("query.tsv","answers.tsv","details.tsv","mechanism.tsv","groups.tsv"))
    row=dp.read_one(dest/"query.tsv")
    truth=[int(0<=int(q["d"])<=int(q["k"])) for q in read_rows(work/f"{split}.tsv")]
    assert [int(q["yes"]) for q in read_rows(dest/"answers.tsv")]==truth
    assert int(row["index_bytes"])<=4*n
    return dict(**identity,scans=int(row["scans"]),queries=len(truth),index_bytes=int(row["index_bytes"]),
                table_sha256=receipt["table_sha256"],receipt_sha256=digest(dest/"receipt.json"),
                raw_path=str(dest.relative_to(ROOT)))


def read_config(path):
    return {int(r["root"]):[0,0] for r in read_rows(path)}


def write_config(path,radii):
    path.write_text("root\tin\tout\n"+"".join(
        f"{u}\t{h[0]}\t{h[1]}\n" for u,h in sorted(radii.items())))


def score_audit(binary,pilot,output,graph,source):
    directory=pilot/"diagnostic"/graph
    selected=read_rows(directory/"actions.tsv")
    results=[]
    for alternative in read_rows(directory/"diagnostics.tsv"):
        round_no=int(alternative["round"])
        rank=int(alternative["rank"])
        current=selected[round_no-1]
        radii=read_config(directory/"radii.tsv")
        for action in [*selected[:round_no-1],alternative]:
            radii[int(action["root"])][int(action["direction"])]=int(action["new_h"])
        root=output/graph/"scores"/f"{round_no}-{rank}"
        root.mkdir(parents=True,exist_ok=True)
        config=root/"radii.tsv"
        write_config(config,radii)
        row=replay(binary,root/"train",config,source,
                   dict(graph=graph,method="wide-joint",round=round_no,rank=rank,split="train"))
        assert row["scans"]==int(alternative["diagnostic_scans"])
        additional=row["index_bytes"]-int(current["bytes_before"])
        assert additional>=0
        saved=int(alternative["actual_saved"])
        predicted=int(alternative["predicted_scans"])
        results.append(dict(**row,increment_bytes=additional,predicted_scans=predicted,
                            actual_saved=saved,predicted_per_byte=predicted/max(1,additional),
                            actual_per_byte=saved/max(1,additional)))
    return results


def run(pilot, output, cpu):
    os.sched_setaffinity(0,{cpu})
    os.environ["KHOP_CANONICAL_EDGES"]="1"
    os.environ["KHOP_QUERY_REPEATS"]="5"
    binary,_=compile_measurement()
    results,scores=[],[]
    for graph in PILOT:
        source=graph_inputs(graph)
        base=pilot/"runs"/graph/"space-4"/"pair-1"
        methods=("wide-static","wide-joint")
        traces={m:read_rows(base/m/"fit/actions.tsv") for m in methods}
        count=min(map(len,traces.values()))
        for method in methods:
            root=output/graph/method
            root.mkdir(parents=True,exist_ok=True)
            radii=read_config(base/method/"fit/radii.tsv")
            for action in traces[method][:count]:
                radii[int(action["root"])][int(action["direction"])]=int(action["new_h"])
            config=root/"radii.tsv"
            write_config(config,radii)
            for split in ("train","benchmark"):
                row=replay(binary,root/split,config,source,
                           dict(graph=graph,method=method,matched_actions=count,split=split))
                results.append(dict(**row,active_roots=sum(any(h) for h in radii.values()),
                                    active_directions=sum(bool(v) for h in radii.values() for v in h)))
        scores.extend(score_audit(binary,pilot,output,graph,source))
    save_rows(output.parent/"matched-actions.tsv",results)
    if scores:
        save_rows(output.parent/"action-scores.tsv",scores)
    print(f"Verified {len(results)} matched-action replays and {len(scores)} marginal scores",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot",type=Path,required=True)
    parser.add_argument("--cpu",type=int,default=min(os.sched_getaffinity(0)))
    args=parser.parse_args()
    pilot=args.pilot.resolve()
    run(pilot,pilot/"matched-actions",args.cpu)
