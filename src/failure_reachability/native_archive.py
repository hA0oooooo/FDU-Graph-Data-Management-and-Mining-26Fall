"""Recover native index timings, audit their published summaries and restore Wiki inputs."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import random
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from break_even import INDEXED, measure_input
from review_eval import FLAGS, HERE, MEMORY, digest, records, write_rows
from showcase_cross import freeze_pressure, select_warm, write_evidence
from space_diagnostics import BASE, KEY, PUBLISHED, pareto, verify, write

OUT = PUBLISHED.parent / "refinement"
CURVES = BASE / "break-even/curves"
CROSS = BASE / "showcase/cross"
PAIRED = BASE / "showcase/faults/paired"
PRIOR = "prior-three-graphs"
EXTRA = "four-additional-graphs"
ACTIVE = "wiki-active-sensitivity"
MATCHED = "matched-original-order"
BRANCHES = ("outside_k", "survives_shortest", "fails_tight", "fallback_yes", "fallback_no")


def read(path):
    return json.loads(path.read_text())


def published():
    hashes = read(PUBLISHED / "manifest.json")["tables_sha256"]
    for name in ("indexed.tsv", "effective-support.tsv"):
        verify(PUBLISHED / name, hashes[name])
    return records(PUBLISHED / "indexed.tsv")


def streams():
    for row in published():
        if row["phase"] == "cold" and row["method"] == "direct-rank":
            yield tuple(row[k] for k in KEY), int(row["queries"])
    for row in records(PUBLISHED / "effective-support.tsv"):
        for profile in ("flip-0", "flip-50"):
            yield (MATCHED, row["graph"], row["group"], profile), int(row["mixed_requests"])


def classify(path, sources, n):
    # A deleted distance larger than d proves failure of every original shortest path.
    counts = Counter()
    for row in records(path):
        d, after, k = (int(row[k]) for k in ("original", "deleted", "k"))
        if not (0 <= d <= after and 0 <= k <= 6 and int(row["source"]) in sources):
            raise ValueError(f"{path}: invalid distance, threshold or source")
        branch = ("outside_k" if d > k else "survives_shortest" if d == after else
                  "fails_tight" if d == k else "fallback_yes" if after <= k else "fallback_no")
        counts[branch] += 1
    if sum(counts.values()) != n:
        raise ValueError(f"{path}: request count mismatch")
    return {b: counts[b] for b in BRANCHES}


def workload(directory, protocol, profile):
    if protocol == MATCHED:
        return directory / f"{profile}-requests.tsv"
    if profile == "natural":
        return directory / "natural-flow/natural-unique.tsv"
    return directory / (f"stress-flow/{profile}.tsv" if protocol == PRIOR else "pressure-input-exact.tsv")


def recheck_inputs(out, curves, cross, paired):
    roots = {PRIOR: curves, EXTRA: cross, ACTIVE: cross / "wiki-active-support", MATCHED: paired}
    info = read(out / "native-manifest.json")
    expected = {tuple(r[k] for k in KEY): r for r in records(out / "native-first-arrival.tsv")}
    for item in info["streams"]:
        key = tuple(item[k] for k in KEY)
        protocol, graph, group, profile = key
        directory = roots[protocol] / graph / f"group-{group}"
        path = workload(directory, protocol, profile)
        sources = directory / "sources.txt"
        verify(sources, item["sources_sha256"])
        verify(path, item["input_sha256"])
        if protocol != MATCHED:
            warm = directory / ("stress-flow/natural.tsv" if protocol == PRIOR else "warm.tsv")
            verify(warm, item["warm_file_sha256"])
        row = expected.pop(key)
        counts = classify(path, set(map(int, sources.read_text().split())), int(row["queries"]))
        if any(int(row[k]) != n for k, n in counts.items()):
            raise ValueError(f"{key}: changed first-arrival branch counts")
    if expected:
        raise ValueError("incomplete input audit")
    print("Verified 34 streams against archived inputs and branch counts")


def historical_code(root):
    info = read(root / "protocol.json")
    if "source_sha256" in info:
        info["files"] = info["source_sha256"]
    for path, sha in info["files"].items():
        if path.startswith("src/"):
            verify(root / "source" / path, sha)
    for name, sha in info["binaries"].items():
        verify(root / name, sha)
    return dict(protocol_sha256=digest(root / "protocol.json"), **{
        k: info[k] for k in ("git_head", "compiler", "files", "flags", "binaries", "cap",
                             "memory_limit_bytes", "threads_per_process", "repeats")})


def extract(out):
    roots = {PRIOR: CURVES, EXTRA: CROSS, ACTIVE: CROSS / "wiki-active-support", MATCHED: PAIRED}
    code = {p: historical_code(roots[p]) for p in (PRIOR, EXTRA, MATCHED)}
    wiki = read(roots[ACTIVE] / "wiki-Talk/group-1/receipt.json")
    verify(roots[ACTIVE] / "run.py", wiki["launcher_sha256"])
    verify(CROSS / "protocol.json", wiki["parent_protocol_sha256"])
    verify(CROSS / "break-even", wiki["bench_sha256"])
    verify(CROSS / "workload", wiki["workload_sha256"])
    code[ACTIVE] = dict(parent=EXTRA, launcher_sha256=wiki["launcher_sha256"])
    archive, summaries, inputs = [], [], []
    for key, n in streams():
        protocol, graph, group, profile = key
        directory = roots[protocol] / graph / f"group-{group}"
        prior = protocol == PRIOR
        receipt = read((directory.parent if prior else directory) / "receipt.json")
        config = receipt["groups"][int(group)-1] if prior else receipt
        meta = read(directory / f"{profile}.json")
        if meta["status"] != "verified":
            raise ValueError(f"{key}: unverified original stream")
        sources = directory / "sources.txt"
        verify(sources, config.get("source_sha256") or config["sources_sha256"])
        ids = list(map(int, sources.read_text().split()))
        path = workload(directory, protocol, profile)
        verify(path, meta["workload_sha256" if prior or protocol == MATCHED else "input_sha256"])
        tags = dict(zip(KEY, key))
        counts = classify(path, set(ids), n)
        summaries.append(dict(**tags, queries=n, **counts, workload_sha256=digest(path)))
        item = dict(**tags, graph_sha256=receipt["graph_sha256"], sources=ids, sources_sha256=digest(sources),
                    input_sha256=digest(path), **{k: config[k] for k in
                    ("seed", "source_seed", "natural_seed", "stress_seed") if k in config})
        inputs.append(item)
        if protocol == MATCHED:
            continue
        raw = directory / f"{profile}.tsv"
        warm = directory / ("stress-flow/natural.tsv" if prior else "warm.tsv")
        if prior:
            verify(warm, meta["warm_sha256"])
        else:
            verify(raw, meta["timings_sha256"])
            if protocol == EXTRA:
                verify(warm, receipt["warm_sha256"])
        item.update(timings_sha256=digest(raw), warm_file_sha256=digest(warm))
        archive.extend({**tags, **r} for r in records(raw)
                       if r["method"] in INDEXED and int(r["queries"]) == n)
    out.mkdir(parents=True, exist_ok=True)
    write(out / "native-rounds.tsv", archive)
    write(out / "native-first-arrival.tsv", summaries)
    tables = {name: digest(out / name) for name in ("native-rounds.tsv", "native-first-arrival.tsv")}
    rule = {k: wiki[k] for k in ("source_pool_sha256", "matched_control_sha256", "frozen_probe_support", "seed")}
    rule["generator_seed"] = wiki["seed"] + 9701
    rule["excluded_roots"] = read(PUBLISHED.parent / "wiki-Talk/uniform/protocol.json")["roots"]
    write_evidence(out / "native-manifest.json", dict(tables_sha256=tables, code=code, streams=inputs,
                   wiki=rule, timing="Full-length endpoint only. One build per cold/replay pair. Source lookup included."))
    audit(out)


def audit(out):
    info = read(out / "native-manifest.json")
    for name, sha in info["tables_sha256"].items():
        verify(out / name, sha)
    raw = records(out / "native-rounds.tsv")
    groups = defaultdict(dict)
    for row in raw:
        key = tuple(row[k] for k in (*KEY, "phase", "method"))
        i = int(row["round"])
        if i in groups[key] or row["method"] not in INDEXED:
            raise ValueError(f"{key}: duplicate round or unknown method")
        groups[key][i] = row
    target = published()
    if len(target) != 208 or len(groups) != len(target):
        raise ValueError("expected 26 cells, four methods, two phases")
    for row in target:
        key = tuple(row[k] for k in (*KEY, "phase", "method"))
        part = groups[key]
        if set(part) != set(range(5)) or {r["queries"] for r in part.values()} != {row["queries"]}:
            raise ValueError(f"{key}: incomplete rounds or wrong workload size")
        for i, r in part.items():
            cold = groups[(*key[:4], "cold", key[-1])][i]
            warmup = (128 if key[0] == PRIOR else 64) if key[4] == "warm-replay" else 0
            if int(r["warmup"]) != warmup or any(r[k] != cold[k] for k in ("build_ns", "index_bytes")):
                raise ValueError(f"{key}: inconsistent cold/replay pair")
        values = {k: median(int(r[k]) for r in part.values())
                  for k in ("build_ns", "query_ns", "index_bytes", "workspace_bytes")}
        values.update(total_ns=median(int(r["build_ns"])+int(r["query_ns"]) for r in part.values()),
                      query_ns_per_request=values["query_ns"]/int(row["queries"]),
                      peak_kib=max(int(r["peak_kib"]) for r in part.values()))
        if any(float(row[k]) != value for k, value in values.items()):
            raise ValueError(f"{key}: published aggregate differs")
    points = pareto(target, raw)
    if [{k: str(v) for k, v in r.items()} for r in points] != records(OUT / "space-pareto.tsv"):
        raise ValueError("frontier differs from published points")
    direct = [r for r in points if r["method"] == "direct-rank"]
    def wins(field):
        return sum(all(float(row[field]) < float(other[field]) for other in points
                       if other["method"] != "direct-rank" and all(other[k] == row[k] for k in KEY))
                   for row in direct)
    print(f'{len(raw)} rows, {len(direct)} cells: fastest build {wins("build_ns")}, '
          f'fastest replay {wins("warm_ns")}, frontier {sum(r["nondominated"] for r in direct)}, '
          f'all 5 rounds {sum(r["frontier_rounds_of_5"] == 5 for r in direct)}')
    expected = dict(streams())
    counts = records(out / "native-first-arrival.tsv")
    inputs = {}
    for r in info["streams"]:
        ids = "".join(f"{v}\n" for v in r["sources"]).encode()
        if sha256(ids).hexdigest() != r["sources_sha256"]:
            raise ValueError("source IDs differ from archived hash")
        inputs[tuple(r[k] for k in KEY)] = r["input_sha256"]
    if len(expected) != 34 or len(counts) != 34 or len(info["streams"]) != 34 or set(expected) != set(inputs):
        raise ValueError("expected 26 indexed and eight matched streams")
    totals = Counter()
    for row in counts:
        key = tuple(row[k] for k in KEY)
        c = {k: int(row[k]) for k in BRANCHES}
        if (expected.pop(key) != int(row["queries"]) or inputs[key] != row["workload_sha256"]
                or sum(c.values()) != int(row["queries"]) or min(c.values()) < 0):
            raise ValueError(f"{key}: inconsistent first-arrival counts")
        totals.update(c)
    fallback = totals["fallback_yes"] + totals["fallback_no"]
    print(f'{len(counts)} streams: {sum(totals.values())} positions, {fallback} fallbacks, '
          f'{totals["fallback_yes"]} successful detours')


def restore_wiki(out, cross, cpu):
    info = read(out / "native-manifest.json")
    spec = info["wiki"]
    active = next(x for x in info["streams"] if x["protocol"] == ACTIVE)
    random_group = next(x for x in info["streams"] if x["graph"] == "wiki-Talk" and x["protocol"] == EXTRA)
    pool = Path("dataset/workloads/wiki-Talk/benchmark-uniform.tsv")
    graph = Path("dataset/prepared/wiki-Talk.edges")
    verify(pool, spec["source_pool_sha256"])
    verify(graph, active["graph_sha256"])
    probes = Counter()
    for row in records(pool):
        s = int(row["s"])
        if s not in spec["excluded_roots"]:
            probes[s] += int(0 < int(row["d"]) <= 6)
    controls = sorted(v for v, count in probes.items() if not count and v not in random_group["sources"])
    roots = sorted(v for v in probes if probes[v]) + random.Random(spec["seed"]).sample(controls, 2)
    if roots != active["sources"] or {str(s): probes[s] for s in roots} != spec["frozen_probe_support"]:
        raise ValueError("Wiki probe selection differs")
    dest = cross / "wiki-active-support/wiki-Talk/group-1"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        binary = work / "workload"
        directory = work / "inputs"
        directory.mkdir()
        sources = directory / "sources.txt"
        sources.write_text("".join(f"{r}\n" for r in roots))
        verify(sources, active["sources_sha256"])
        raw = directory / "stress-flow"
        n = read(Path("dataset/frozen/wiki-Talk.json"))["nodes"]
        subprocess.run(["g++", *FLAGS, HERE / "review_queries.cpp", "-o", binary], check=True)
        subprocess.run(["taskset", "-c", str(cpu), "prlimit", f"--as={MEMORY}", "--", binary,
                        str(n), graph, sources, "6", str(spec["generator_seed"]), raw, "generate", "80"], check=True)
        freeze_pressure(raw, directory)
        pressure = directory / "pressure-input-exact.tsv"
        warm = directory / "warm.tsv"
        select_warm(raw / "natural.tsv", [pressure], warm)
        verify(pressure, active["input_sha256"])
        verify(warm, active["warm_file_sha256"])
        verify(directory / "matched-control.tsv", spec["matched_control_sha256"])
        samples = measure_input(pressure, "wiki-Talk", 1, "flip-50")
        write_rows(directory / "flip-50-input.tsv", samples)
        write_evidence(directory / "flip-50.json", dict(status="verified", input_sha256=digest(pressure)))
        write_evidence(directory / "receipt.json", dict(sources=roots, sources_sha256=digest(sources),
                                                       graph_sha256=digest(graph), warm_sha256=digest(warm)))
        directory.rename(dest)
    print(f"Restored {len(roots)} Wiki sources and {samples[-1]['queries']} requests in {dest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("extract", "verify", "verify-inputs", "restore-wiki"))
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--curves", type=Path, default=BASE / "curves-recheck")
    parser.add_argument("--paired", type=Path, default=BASE / "effective-recheck")
    parser.add_argument("--cross", type=Path, default=BASE / "cross-recheck")
    parser.add_argument("--cpu", type=int, default=0)
    args = parser.parse_args()
    if args.action == "extract":
        extract(args.out)
    elif args.action in ("verify", "verify-inputs"):
        audit(args.out)
        if args.action == "verify-inputs":
            recheck_inputs(args.out, args.curves, args.cross, args.paired)
    else:
        restore_wiki(args.out, args.cross, args.cpu)
