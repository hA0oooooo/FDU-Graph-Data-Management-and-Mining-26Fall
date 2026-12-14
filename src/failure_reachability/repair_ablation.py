"""Build and verify same-layout support repair and propagation ablations."""
import argparse
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
import subprocess

from mechanism import BASE, GRAPHS, cases
from review_eval import FLAGS, MEMORY, ROOT, digest, records

METHODS = ("original", "two-pass", "fused", "skip-terminal", "direct-output",
           "full", "change", "change-skip-empty")
WORK = ROOT / "cache/failure-reachability/repair-check"
BINARY = WORK / "repair_ablation"


def inputs():
    return [(name, args, roots) for graph in (*GRAPHS, "synthetic")
            for name, args, roots in cases(graph) if not name.startswith(("early-", "late-"))]


def measure(jobs, cpus):
    WORK.mkdir(parents=True, exist_ok=True)
    subprocess.run(["g++", *FLAGS, "-MMD", "-MF", "repair.d",
                    "../../../src/failure_reachability/repair_ablation.cpp", "-o", BINARY.name],
                   cwd=WORK, check=True)
    deps = (WORK / "repair.d").read_text().replace("\\\n", "").split()[1:]
    source = {str((WORK / path).resolve().relative_to(ROOT)): digest(WORK / path) for path in deps}
    meta = dict(compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip(),
                flags=FLAGS, address_limit=MEMORY, threads=1, concurrent_jobs=len(cpus), rounds=5, horizon=6,
                input_sha256=digest(ROOT / BASE / "mechanism-inputs.tsv"),
                sources=source, binary_sha256=digest(BINARY))
    (WORK / "manifest.json").write_text(json.dumps(meta, indent=2)+"\n")

    def worker(slot):
        for name, args, roots in jobs[slot::len(cpus)]:
            with (WORK / (name+".tsv")).open("w") as stream:
                subprocess.run(["taskset", "-c", str(cpus[slot]), "prlimit", f"--as={MEMORY}", "--",
                                BINARY, *args, *map(str, roots)], stdout=stream, check=True)

    with ThreadPoolExecutor(len(cpus)) as pool:
        list(pool.map(worker, range(len(cpus))))


def summarize(rows):
    results = []
    expected = {(i,m) for i in range(-1,5) for m in METHODS}
    frozen = records(ROOT / BASE / "mechanism-inputs.tsv")
    groups = {g:{int(r["source"]):r["cohort"] for r in frozen if r["graph"]==g} for g in GRAPHS}
    groups.update({name:roots for name,_,roots in cases("synthetic")
                   if name.startswith(("lateral-", "forward-"))})
    for graph, roots in groups.items():
        for source, cohort in roots.items():
            items = [r for r in rows if r["graph"] == graph and int(r["source"]) == source]
            if len(items) != len(expected) or {(int(r["round"]), r["method"]) for r in items} != expected:
                raise ValueError(f"missing or duplicated run for {graph} {source}")
            if {r["cohort"] for r in items}!={cohort} or len({(r["digest"],r["index_bytes"]) for r in items})!=1:
                raise ValueError(f"index mismatch for {graph} {source}")
            diag = {r["method"]:r for r in items if r["round"] == "-1"}
            if len({d["reached"] for d in diag.values()})!=1:
                raise ValueError(f"reach count mismatch for {graph} {source}")
            for key in ("ball_edges","tight_edges","affected_targets","support_scans","repair_scans"):
                if len({diag[m][key] for m in METHODS[:5]}) != 1:
                    raise ValueError(f"support diagnostic mismatch for {graph} {source} {key}")
            times = {(int(r["round"]),r["method"]):int(r["build_ns"]) for r in items if r["round"]!="-1"}
            out = dict(graph=graph, cohort=cohort, source=source, reached=diag["change"]["reached"])
            for m in METHODS:
                out[m+"_ms"] = round(median(times[i,m] for i in range(5))/1e6,6)
            for a,b in (("original","two-pass"),("two-pass","fused"),("fused","skip-terminal"),
                        ("skip-terminal","direct-output"),("original","change"),("direct-output","change"),
                        ("full","change"),("change","change-skip-empty")):
                out[a+"_over_"+b] = round(median(times[i,a]/times[i,b] for i in range(5)),6)
            out["change_wins_vs_direct_output"] = sum(times[i,"change"] < times[i,"direct-output"] for i in range(5))
            out["boundary_before"] = int(diag["fused"]["boundary_scans"])
            out["boundary_after"] = int(diag["skip-terminal"]["boundary_scans"])
            results.append(out)
    if len(results) != 16 or len(rows) != len(expected)*len(results):
        raise ValueError("unexpected experiment size")
    return results


def save(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=sorted(rows[0], key=lambda key: key=="digest"), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpus", type=int, nargs="+", help="one physical core per concurrent job")
    parser.add_argument("--out", type=Path, default=BASE)
    parser.add_argument("--verify", action="store_true", help="recalculate paired effects from saved rows")
    args = parser.parse_args()
    out = ROOT / args.out
    raw = out / "repair-rounds.tsv"
    effects = out / "repair-effects.tsv"
    meta = out / "repair-protocol.json"
    if args.verify:
        protocol = json.loads(meta.read_text())
        if digest(raw)!=protocol["rounds_sha256"] or digest(ROOT / BASE / "mechanism-inputs.tsv")!=protocol["input_sha256"]:
            raise ValueError("wrong source list or rounds")
        expected = [{k:str(v) for k,v in row.items()} for row in summarize(records(raw))]
        if expected != records(effects):
            raise ValueError("paired medians disagree with rounds")
        return
    jobs = inputs()
    if args.cpus:
        measure(jobs, args.cpus)
    protocol = json.loads((WORK / "manifest.json").read_text())
    if protocol["input_sha256"]!=digest(ROOT / BASE / "mechanism-inputs.tsv"):
        raise ValueError("source list changed")
    if digest(BINARY)!=protocol["binary_sha256"] or any(
            digest(ROOT / path)!=value for path,value in protocol["sources"].items()):
        raise ValueError("build inputs changed")
    rows = []
    for graph, _, roots in jobs:
        for row in records(WORK / (graph+".tsv")):
            if row["round"] == "-1":
                row["build_ns"] = row["peak_kib"] = ""
                unused = (("active","scans","merges") if row["method"] in METHODS[:5] else
                          ("ball_edges","tight_edges","affected_targets","support_scans","boundary_scans","repair_scans"))
                for key in unused:
                    row[key] = ""
            rows.append(dict(graph=graph,cohort=roots[int(row["source"])],**row))
    summary = summarize(rows)
    out.mkdir(exist_ok=True,parents=True)
    save(raw, rows)
    save(effects, summary)
    protocol["rounds_sha256"] = digest(raw)
    meta.write_text(json.dumps(protocol, indent=2)+"\n")


if __name__ == "__main__":
    main()
