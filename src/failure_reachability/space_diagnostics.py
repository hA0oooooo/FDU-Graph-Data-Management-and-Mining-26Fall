"""Attribute Direct-Rank bytes and query branches on the frozen comparison streams."""
import argparse
import csv
import json
import subprocess
from collections import defaultdict
from pathlib import Path
from statistics import median

from review_eval import FLAGS, HERE, MEMORY, ROOT, digest, records

BASE = Path("cache/failure-reachability")
PUBLISHED = Path("output/failure-reachability/showcase")
KEY = ("protocol", "graph", "group", "profile")


def write(path, rows):
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0], delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def verify(path, expected):
    if digest(path) != expected:
        raise ValueError(f"{path}: input digest mismatch")


def workloads(curves, cross):
    for graph in ("email-Eu-core", "web-Google"):
        for group in (1, 2):
            yield "prior-three-graphs", graph, group, curves, {
                "natural": "natural-flow/natural-unique.tsv", "flip-50": "stress-flow/flip-50.tsv",
                "repeated": "stress-flow/repeated.tsv"}
    yield "four-additional-graphs", "soc-Pokec", 1, cross, {
        "natural": "natural-flow/natural-unique.tsv", "flip-50": "pressure-input-exact.tsv"}
    yield "four-additional-graphs", "wiki-Talk", 1, cross, {"natural": "natural-flow/natural-unique.tsv"}
    yield "wiki-active-sensitivity", "wiki-Talk", 1, cross/"wiki-active-support", {
        "flip-50": "pressure-input-exact.tsv"}


def dominators(costs, method):
    space, latency = costs[method]
    return sorted(name for name, (x,y) in costs.items()
                  if x<=space and y<=latency and (x<space or y<latency))


def pareto(rows, timings):
    cells = defaultdict(list)
    for r in rows:
        if r["phase"] == "warm-replay":
            cells[tuple(r[k] for k in KEY)].append(r)
    replay = defaultdict(list)
    for row in timings:
        if row["phase"] == "warm-replay":
            replay[tuple(row[k] for k in KEY)].append(row)
    if set(replay) != set(cells):
        raise ValueError("archive and published cells differ")
    result = []
    for key, group in sorted(cells.items()):
        methods = {r["method"] for r in group}
        if len(group) != 4 or len(methods) != 4 or len({r["queries"] for r in group}) != 1:
            raise ValueError(f"incomplete native-index cell: {key}")
        queries = int(group[0]["queries"])
        by_round = defaultdict(dict)
        for r in replay[key]:
            sample = by_round[int(r["round"])]
            if int(r["queries"]) != queries or r["method"] in sample:
                raise ValueError(f"wrong length or duplicate timing: {key}")
            sample[r["method"]] = int(r["index_bytes"]), int(r["query_ns"])/queries
        if set(by_round) != set(range(5)) or any(set(sample)!=methods for sample in by_round.values()):
            raise ValueError(f"incomplete raw timing: {key}")
        costs = {r["method"]: (int(r["index_bytes"]), float(r["query_ns_per_request"])) for r in group}
        for r in group:
            method = r["method"]
            space, latency = costs[method]
            observations = [sample[method] for sample in by_round.values()]
            if {x for x,y in observations} != {space} or median(y for x,y in observations) != latency:
                raise ValueError(f"raw timing disagrees with published point: {key}/{method}")
            dominating = dominators(costs, method)
            frontier_rounds = sum(not dominators(sample, method) for sample in by_round.values())
            result.append({**dict(zip(KEY,key)), "queries":queries, "method":method,
                           "index_B":space, "warm_ns":latency, "nondominated":int(not dominating),
                           "dominated_by":",".join(dominating), "frontier_rounds_of_5":frontier_rounds,
                           "build_ns":r["build_ns"], "process_peak_kib":r["peak_kib"]})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--curves", type=Path, default=BASE/"break-even/curves")
    parser.add_argument("--cross", type=Path, default=BASE/"showcase/cross")
    parser.add_argument("--work", type=Path, default=BASE/"refinement/space")
    parser.add_argument("--output", type=Path, default=Path("output/failure-reachability/refinement"))
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=True)
    binary = args.work/"diagnostic"
    subprocess.run(["g++", *FLAGS, HERE/"space_diagnostics.cpp", "-o", binary], check=True, cwd=ROOT)
    index_file = PUBLISHED/"indexed.tsv"
    verify(index_file, json.loads((PUBLISHED/"manifest.json").read_text())["tables_sha256"]["indexed.tsv"])
    archive = PUBLISHED.parent/"refinement/native-rounds.tsv"
    frozen = json.loads(archive.with_name("native-manifest.json").read_text())
    verify(archive, frozen["tables_sha256"][archive.name])
    inputs = {tuple(r[k] for k in KEY): r for r in frozen["streams"]}
    timing = records(index_file)
    by_cell = {tuple(r[k] for k in KEY):r for r in timing if r["phase"]=="warm-replay" and r["method"]=="direct-rank"}
    sources, paths, fingerprints, cohorts = [], [], {}, []
    for protocol, graph, group, parent, streams in workloads(args.curves, args.cross):
        meta = json.loads(Path(f"dataset/frozen/{graph}.json").read_text())
        edges = Path(f"dataset/prepared/{graph}.edges")
        directory = parent/graph/f"group-{group}"
        if graph not in fingerprints:
            verify(edges, meta["edges_sha256"])
            fingerprints[graph] = meta["edges_sha256"]
        source_file = directory/"sources.txt"
        prior = protocol=="prior-three-graphs"
        receipt = json.loads(((parent/graph if prior else directory)/"receipt.json").read_text())
        expected = receipt["groups"][group-1]["source_sha256"] if prior else receipt["sources_sha256"]
        verify(source_file, expected)
        lineage = dict(protocol=protocol, graph=graph, group=group, sources_sha256=expected, streams_sha256={})
        prefix = args.work/f"{protocol}-{graph}-{group}"
        raw_sources, raw_paths = prefix.with_suffix(".sources.tsv"), prefix.with_suffix(".paths.tsv")
        command = ["taskset","-c",str(args.cpu),"prlimit",f"--as={MEMORY}","--",binary,str(meta["nodes"]),
                   edges,source_file,raw_sources,raw_paths]
        flip_counts = {}
        for profile, rel in streams.items():
            status = json.loads((directory/f"{profile}.json").read_text())
            if status["status"] != "verified":
                raise ValueError("unverified input")
            workload_hash = status["workload_sha256" if prior else "input_sha256"]
            archived = inputs[protocol, graph, str(group), profile]
            if (archived["sources_sha256"] != expected or archived["input_sha256"] != workload_hash
                    or archived["graph_sha256"] != fingerprints[graph]):
                raise ValueError("diagnostic inputs differ from archived native timings")
            verify(directory/rel, workload_hash)
            lineage["streams_sha256"][profile] = workload_hash
            command.extend([profile,directory/rel])
            counts = records(directory/f"{profile}-input.tsv")[-1]
            flip_counts[profile] = int(counts["flip"])
        subprocess.run(command, check=True, cwd=ROOT)
        ids = {"protocol":protocol, "graph":graph, "group":group}
        rs = records(raw_sources)
        qs = records(raw_paths)
        expected_sources = {int(s) for s in source_file.read_text().split()}
        if {int(r["source"]) for r in rs} != expected_sources or len(rs) != len(expected_sources):
            raise ValueError("source decomposition does not match frozen source set")
        for r in rs:
            slots, reached, intervals = (int(r[k]) for k in ("record_slots","reached","intervals"))
            expected_slots = int(r["nodes"]) if r["layout"]=="dense" else reached
            payload = int(r["effective_interval_B"])+int(r["unused_interval_slot_B"])
            if slots!=expected_slots or payload!=30*slots or int(r["effective_interval_B"])!=5*intervals:
                raise ValueError("incorrect slot or interval denominator")
        total_bytes = sum(int(r["index_B"]) for r in rs)
        replacement_bytes = sum(int(r[k]) for r in rs for k in
                                ("replacement_directory_B", "replacement_record_B", "replacement_object_and_source_B"))
        for profile in streams:
            cell = (protocol,graph,str(group),profile)
            alternatives = [r for r in timing if r["phase"]=="warm-replay" and r["method"]!="direct-rank"
                            and tuple(r[k] for k in KEY)==cell]
            if len(alternatives)!=3 or any(int(r["index_bytes"]) != replacement_bytes for r in alternatives):
                raise ValueError(f"{ids}/{profile}: replacement decomposition differs from native indexes")
            original = by_cell[(protocol,graph,str(group),profile)]
            selected = [r for r in qs if r["profile"]==profile]
            if {int(r["source"]) for r in selected} != expected_sources or len(selected)!=len(rs):
                raise ValueError("missing per-source path counts")
            columns = ("outside_h","beyond_k","empty_certificate","nonempty_true","nonempty_flip")
            if (total_bytes != int(original["index_bytes"]) or
                sum(int(r[k]) for r in selected for k in columns) != int(original["queries"]) or
                sum(int(r["nonempty_flip"]) for r in selected) != flip_counts[profile]):
                raise ValueError(f"{ids}/{profile}: group size, path counts or flip counts disagree")
        sources.extend({**ids,**r} for r in rs)
        paths.extend({**ids,**r} for r in qs)
        cohorts.append(lineage)
    frontier = pareto(timing, records(archive))
    write(args.output/"space-by-source.tsv", sources)
    write(args.output/"space-query-paths.tsv", paths)
    write(args.output/"space-pareto.tsv", frontier)
    code = [HERE/"space_diagnostics.py", HERE/"space_diagnostics.cpp", HERE/"algorithm.hpp",
            HERE/"compact.hpp", HERE/"rank.hpp", HERE/"review_eval.py", Path("src/benchmark/graph.hpp"),
            Path("src/baselines/failure/replacement.hpp")]
    manifest = {
        "tables_sha256": {name: digest(args.output/name) for name in (
            "space-by-source.tsv", "space-query-paths.tsv", "space-pareto.tsv")},
        "code_sha256": {str(path): digest(path) for path in code},
        "diagnostic_binary_sha256": digest(binary), "compile_flags": FLAGS,
        "graph_sha256": fingerprints, "cohorts": cohorts,
        "timings_summary_sha256": digest(index_file), "timings_raw_sha256": digest(archive), "address_limit_bytes": MEMORY,
        "units": {"source_rows": len(sources), "source_stream_rows": len(paths), "pareto_points": len(frontier)},
        "slot_accounting": "Dense record_slots=nodes. Sparse record_slots=reached. Each record holds six 5-byte interval slots plus two bytes first/count. Unused=(6*record_slots-intervals)*5. Percentages divide by index_B including source ID, row object and reserved capacities. Shared graph and allocator overhead excluded.",
        "baseline_accounting": "Replacement rank has one Node per graph vertex plus one ReplacementRow per reached vertex, row object and one source ID. Source components are reconstructed from the layout and confirmed against group bytes of all three measured indexes.",
        "classification": "Outside H, present beyond k, empty record, scanned true, scanned false are mutually exclusive. Intervals examined is an additional count of visited entries.",
        "pareto": "Within each protocol, graph, group and profile: minimize index_B and warm_ns, with weak improvement on both and strict on at least one. Point = five-round median. frontier_rounds_of_5 repeats on paired raw rounds. peak is maximum process RSS across those rounds."
    }
    (args.output/"space-verification.json").write_text(json.dumps(manifest, indent=2)+"\n")


if __name__ == "__main__":
    main()
