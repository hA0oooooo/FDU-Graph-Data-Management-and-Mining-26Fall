"""Run a frozen single-source comparison of five exact index constructors."""
import argparse
import csv
import json
from pathlib import Path
from statistics import median
import subprocess

from review_eval import ROOT, digest, records

BASE = Path("output/failure-reachability/refinement")
GRAPHS = ("email-Eu-core", "web-Google", "soc-Pokec")
PATTERNS = ("lateral", "forward", "early", "late")
WIDTHS = (192, 768)
METHODS = ("direct-rank", "subtree-repair", "support-repair", "ssrp-separator", "dso-near-tail")


def cases(graph):
    if graph == "synthetic":
        for width in WIDTHS:
            for pattern in PATTERNS:
                yield f"{pattern}-{width}", ["layered", str(width), pattern], {0: "synthetic"}
    else:
        frozen = json.loads((ROOT / f"dataset/frozen/{graph}.json").read_text())
        edges = ROOT / f"dataset/prepared/{graph}.edges"
        rows = [r for r in records(ROOT / BASE / "mechanism-inputs.tsv") if r["graph"] == graph]
        assert digest(edges) == frozen["edges_sha256"] and all(
            r["graph_sha256"] == frozen["edges_sha256"] for r in rows)
        yield graph, ["file", str(frozen["nodes"]), edges], {int(r["source"]): r["cohort"] for r in rows}


def collect(path, cohort, graph):
    raw = records(path)
    details = []
    effects = []
    for source, tag in cohort.items():
        group = [r for r in raw if int(r["source"]) == source]
        expected = {(r, m) for r in range(-1, 5) for m in METHODS}
        assert len(group) == len(expected) and {(int(r["round"]), r["method"]) for r in group} == expected
        diag = {r["method"]: r for r in group if r["round"] == "-1"}
        assert len({r["digest"] for r in diag.values()}) == len({r["index_bytes"] for r in group}) == 1
        assert len({r["reached"] for r in diag.values()}) == 1
        timing = {(int(r["round"]), r["method"]): int(r["build_ns"]) for r in group}
        prefix = dict(graph=graph, cohort=tag, source=source)
        for raw_row in group:
            detail = dict(raw_row, **prefix)
            diag_only = ("reached", "digest", "encode_ns", "direct_scans", "ball_edges",
                         "tight_edges", "affected_targets", "support_scans", "boundary_scans",
                         "repair_scans", "support_resets", "processed_faults")
            if raw_row["round"] != "-1":
                for key in diag_only:
                    detail[key] = ""
            else:
                if raw_row["method"] != "direct-rank":
                    detail["direct_scans"] = ""
                if raw_row["method"] != "support-repair":
                    for key in diag_only[4:]:
                        detail[key] = ""
            details.append(detail)
        row = dict(**prefix, reached=diag["direct-rank"]["reached"], index_bytes=group[0]["index_bytes"])
        for method in METHODS:
            row[method+"_ms"] = round(median(timing[i,method] for i in range(5))/1e6, 6)
        alt = min(METHODS[1:], key=lambda m: median(timing[i,m] for i in range(5)))
        row["fastest_alternative"] = alt
        for key, method in (("support","support-repair"), ("fastest",alt)):
            ratios = [timing[i,method]/timing[i,"direct-rank"] for i in range(5)]
            for label, value in (("min",min(ratios)), ("median",median(ratios)), ("max",max(ratios))):
                row[f"{key}_over_direct_{label}"] = round(value, 4)
        row["direct_wins_all"] = sum(all(timing[i,"direct-rank"] < timing[i,m] for m in METHODS[1:]) for i in range(5))
        support = diag["support-repair"]
        for k in ("ball_edges","tight_edges","affected_targets","support_scans","boundary_scans",
                  "repair_scans","support_resets","processed_faults"):
            row[k] = int(support[k])
        row["support_all_scans"] = (2*row["ball_edges"]+row["support_scans"]+
                                    row["boundary_scans"]+row["repair_scans"])
        row["direct_scans"] = int(diag["direct-rank"]["direct_scans"])
        effects.append(row)
    assert len(raw) == len(cohort)*30
    return details, effects


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", choices=(*GRAPHS,"synthetic","summarize"))
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=BASE)
    parser.add_argument("--layer-repeat", type=Path,
                        help="include a second complete synthetic run in the summary")
    args = parser.parse_args()
    work = ROOT / args.work
    if args.graph != "summarize":
        if args.cpu is None:
            parser.error("--cpu is required for timing")
        for name, graph_args, cohort in cases(args.graph):
            path = work / (name+".tsv")
            cmd = ["taskset","-c",str(args.cpu),"prlimit","--as=8589934592","--",work/"mechanism",
                   *graph_args,path,*map(str,cohort)]
            subprocess.run(cmd, check=True, timeout=2400)
            collect(path,cohort,name)
        return
    rows, effects = [], []
    for graph in (*GRAPHS,"synthetic"):
        for name, _, cohort in cases(graph):
            raw, summarized = collect(work/(name+".tsv"),cohort,name)
            rows.extend(raw)
            effects.extend(summarized)
    tables = {"mechanism-rounds": rows, "mechanism-effects": effects}
    if args.layer_repeat:
        main_effects = {r["graph"]: r for r in effects if r["cohort"] == "synthetic"}
        comparisons = []
        for name, _, cohort in cases("synthetic"):
            _, confirmation = collect(ROOT / args.layer_repeat / (name+".tsv"), cohort, name)
            result = {"case": name}
            for tag, effect in (("main",main_effects[name]), ("independent",confirmation[0])):
                for key in ("direct-rank_ms","support-repair_ms","support_over_direct_median","direct_wins_all"):
                    result[tag+"_"+key] = effect[key]
            comparisons.append(result)
        tables["mechanism-layer-check"] = comparisons
    out = ROOT / args.out
    out.mkdir(exist_ok=True, parents=True)
    for name, data in tables.items():
        with (out/(name+".tsv")).open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=data[0], delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)


if __name__ == "__main__":
    main()
