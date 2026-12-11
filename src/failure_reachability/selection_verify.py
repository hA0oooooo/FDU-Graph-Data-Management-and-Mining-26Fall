"""Verify selection artifacts against the frozen plan and raw experiment records."""
import argparse
import json
from collections import Counter
from pathlib import Path

from review_eval import digest, records
from selection_inputs import CONFIRMATION, DEVELOPMENT, OUT, WORK


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work",type=Path,default=WORK)
    parser.add_argument("--out",type=Path,default=OUT)
    args=parser.parse_args()
    work,out=args.work,args.out
    frozen=json.loads((out/"inputs.json").read_text())
    for g,spec in frozen["graphs"].items():
        assert len({r["source"] for r in spec["selected"]})==len(spec["selected"])
        assert not {r["source"] for r in spec["selected"]} & set(spec["exclusions"])
        assert len([r for r in spec["selected"] if r["degree"]])==(12 if g in DEVELOPMENT else 8)
    runs=records(out/"construction-rounds.tsv")
    diagnostics=[r for r in runs if r["round"]=="-1"]
    repeats=Counter((r["graph"],r["source"],r["variant"]) for r in runs if r["round"]!="-1")
    assert all(v==5 for v in repeats.values())
    actual=records(out/"window-inputs.tsv")
    for cell in actual:
        path=work/cell["graph"]/"requests"/f"{cell['source']}-{cell['flow']}-{cell['period']}.tsv"
        assert digest(path)==cell["sha256"]
    timings=records(out/"window-rounds.tsv")
    counts=Counter((r["graph"],r["source"],r["flow"],r["window"],r["queries"]) for r in timings)
    assert all(v==20 for v in counts.values())
    policies=records(out/"window-decisions.tsv")
    costs={(r["graph"],r["source"],r["flow"],r["window"],r["queries"],r["round"],r["method"]):
           int(r["build_ns"])+int(r["query_ns"]) for r in timings}
    threshold=json.loads((out/"window-rule.json").read_text())["threshold"]
    for r in policies:
        actual_cost=int(r["decision_ns"])+costs[r["graph"],r["source"],r["flow"],"1",r["current"],r["round"],r["chosen"]]
        assert int(r["total_ns"])==actual_cost
        assert int(r["both_windows_ns"])==actual_cost+costs[r["graph"],r["source"],r["flow"],"0",r["previous"],r["round"],r["first_method"]]
        if r["policy"] in ("previous-count","announced-count"):
            n=int(r["previous"] if r["policy"]=="previous-count" else r["current"])
            assert (r["chosen"]=="build")==bool(threshold is not None and n>=threshold)
    files=sorted(x for x in out.iterdir() if x.is_file() and x.name!="verification.json")
    sources=[*Path("src/failure_reachability").glob("selection*.*"),
             Path("src/failure_reachability/online_fault_cache.hpp")]
    versions={"development_construction_binary":work/"selection-construction-dev",
              "development_construction_source":work/"construction-dev.cpp",
              "workload_and_development_window_binary":work/"selection-bench",
              "workload_and_development_window_source":work/"selection-measured.cpp",
              "confirmation_and_decision_binary":work/"selection",
              "confirmation_and_decision_source":work/"confirmation-as-measured.cpp"}
    receipt=dict(construction=dict(sources=len({(r["graph"],r["source"]) for r in runs}),
            development_graphs=DEVELOPMENT,confirmation_graphs=CONFIRMATION,
            diagnostic_rows=len(diagnostics),distinct_timed_pairs=len(repeats),
            oracle_comparisons=sum(int(r["oracle_checks"]) for r in diagnostics)),
        windows=dict(generated_streams=len(actual),unique_requests=sum(int(r["available"]) for r in actual),
                     flips=sum(int(r["flips"]) for r in actual),timed_cells=len(counts),method_round_rows=len(timings),
                     checked_queries=sum(int(r["queries"]) for r in timings),joined_policy_rows=len(policies)),
        source_sha256={str(p):digest(p) for p in sorted(sources)},
        measured_versions_sha256={k:digest(v) for k,v in versions.items()},
        published_sha256={p.name:digest(p) for p in files})
    (out/"verification.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(json.dumps({k:receipt[k] for k in ("construction","windows")},indent=2))


if __name__=="__main__":
    main()
