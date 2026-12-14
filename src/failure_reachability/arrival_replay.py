"""Replay archived multi-source single-edge failures with a fresh index per method and round."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from queue import Queue, Empty
from statistics import median
import subprocess

from native_archive import ACTIVE, CROSS, CURVES, EXTRA, MATCHED, OUT, PAIRED, PRIOR, read, workload
from review_eval import FLAGS, HERE, MEMORY, digest, records
from showcase_cross import write_evidence
from space_diagnostics import BASE, KEY, verify, write

METHODS = ("direct-rank", "dag-bi", "reverse", "endpoint", "adaptive")
WORK = BASE / "arrival"
ROUND = ("method", "round", "pass", "queries", "yes", "resident_B", "build_ns", "query_ns")
DIAG = ROUND[:6] + ("roots", "fallback_yes", "expanded", "scans", "hits", "shared")
FILES = ("arrival-rounds.tsv", "arrival-diagnostics.tsv")


def stream_key(r):
    return tuple(r[k] for k in KEY)


def tasks():
    return read(OUT / "native-manifest.json")["streams"]


def path(work, item):
    return work / ("-".join(stream_key(item)) + ".tsv")


def replay_args(description, work, out):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("action", choices=("run", "aggregate", "verify"))
    p.add_argument("--work", type=Path, default=work)
    p.add_argument("--out", type=Path, default=out)
    p.add_argument("--cpus", type=int, nargs="+", default=[0])
    p.add_argument("--curves", type=Path, default=CURVES)
    p.add_argument("--cross", type=Path, default=CROSS)
    p.add_argument("--paired", type=Path, default=PAIRED)
    return p.parse_args()


def compile_runner(args, source, name, inputs, **settings):
    args.work.mkdir(parents=True, exist_ok=True)
    exe = args.work / name
    src = HERE / source
    subprocess.run(["g++", *FLAGS, src, "-o", exe], check=True)
    deps = subprocess.check_output(["g++", *FLAGS, "-MM", src], text=True).replace("\\\n", " ").split()[1:]
    files = [Path(p).resolve().relative_to(Path.cwd()) for p in deps]
    protocol = dict(**settings, cap=6, slots_per_source=4096, workers=len(args.cpus),
                    threads_per_worker=1, memory_limit_bytes=MEMORY, flags=FLAGS, binary_sha256=digest(exe),
                    compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip(),
                    files_sha256={str(p): digest(p) for p in files}, inputs_sha256=inputs)
    write_evidence(args.work / "protocol.json", protocol)
    return exe


def verified_stream(args, item):
    protocol, graph, group, profile = stream_key(item)
    roots = {PRIOR: args.curves, EXTRA: args.cross, MATCHED: args.paired, ACTIVE: args.cross / "wiki-active-support"}
    directory = roots[protocol] / graph / f"group-{group}"
    sources = directory / "sources.txt"
    flow = workload(directory, protocol, profile)
    verify(sources, item["sources_sha256"])
    verify(flow, item["input_sha256"])
    return sources, flow


def replay_jobs(args, exe):
    # Keep the same largest-first order for prefix and full-stream timing.
    order = {"soc-Pokec": 0, "soc-LiveJournal1": 1, "wiki-Talk": 2, "cit-Patents": 3}
    graphs = {}
    for item in sorted(tasks(), key=lambda r: order.get(r["graph"], 4)):
        graph = item["graph"]
        edges = Path(f"dataset/prepared/{graph}.edges")
        if graph not in graphs:
            n = read(Path(f"dataset/frozen/{graph}.json"))["nodes"]
            graphs[graph] = (str(n), digest(edges))
        n, sha = graphs[graph]
        if sha != item["graph_sha256"]:
            raise ValueError(f"{graph}: graph mismatch")
        sources, flow = verified_stream(args, item)
        yield path(args.work, item), [exe, n, edges, sources, flow]


def run_job(cpu, dest, cmd):
    with dest.open("w") as f:
        subprocess.run(["taskset", "-c", str(cpu), "prlimit", f"--as={MEMORY}", "--", *cmd],
                       stdout=f, check=True)


def run(args):
    exe = compile_runner(args, "arrival_replay.cpp", "arrival", digest(OUT / "native-manifest.json"))
    jobs = Queue()
    for job in replay_jobs(args, exe):
        jobs.put(job)

    def worker(cpu):
        while True:
            try:
                dest, cmd = jobs.get_nowait()
            except Empty:
                return
            run_job(cpu, dest, cmd)
            print(dest.stem, "verified", flush=True)
    with ThreadPoolExecutor(len(args.cpus)) as pool:
        list(pool.map(worker, args.cpus))


def check(rows, diagnostics):
    inputs = {stream_key(r): r for r in records(OUT / "native-first-arrival.tsv")}
    if len(inputs) != 34 or set(inputs) != {stream_key(r) for r in tasks()}:
        raise ValueError("incomplete frozen input set")
    expected = set(product(inputs, METHODS, [-1] if diagnostics else range(5), (0, 1)))
    keyed = {}
    for row in rows:
        key, method = stream_key(row), row["method"]
        sample = key, method, int(row["round"]), int(row["pass"])
        if sample not in expected:
            raise ValueError(f"duplicate or unknown observation {sample}")
        expected.remove(sample)
        keyed[sample] = row
        truth = inputs[key]
        n = int(truth["queries"])
        yes = int(truth["survives_shortest"]) + int(truth["fallback_yes"])
        if int(row["queries"]) != n or int(row["yes"]) != yes or int(row["resident_B"]) <= 0:
            raise ValueError(f"inconsistent outcomes or memory {sample}")
        if diagnostics:
            success = int(truth["fallback_yes"]) if method != "direct-rank" else 0
            roots = success + (int(truth["fallback_no"]) if method != "direct-rank" else 0)
            if int(row["roots"]) != roots or int(row["fallback_yes"]) != success:
                raise ValueError(f"incorrect unresolved requests {sample}")
            hits, shared = int(row["hits"]), int(row["shared"])
            if shared > hits or (shared and method != "adaptive") or (hits and method not in ("adaptive", "endpoint")):
                raise ValueError(f"incorrect cache attribution {sample}")
        elif min(int(row[k]) for k in ("build_ns", "query_ns")) <= 0:
            raise ValueError(f"nonpositive timing {sample}")
    if expected:
        raise ValueError(f"missing {len(expected)} observations")
    if not diagnostics:
        for (key, method, i, phase), row in keyed.items():
            if row["build_ns"] != keyed[key, method, i, 0]["build_ns"]:
                raise ValueError("mismatched build/replay")
    return keyed


def summarize(timings, diagnostic):
    rounds = check(timings, False)
    stats = check(diagnostic, True)
    summary = []
    for item in tasks():
        key = stream_key(item)
        for method in METHODS:
            diag = stats[key, method, -1, 0]
            n = int(diag["queries"])
            r = {k: diag[k] for k in (*KEY, "method", "queries", "yes")}
            def values(phase, field):
                return [int(rounds[key, method, i, phase][field]) for i in range(5)]
            for phase, tag in enumerate(("first", "replay")):
                if set(values(phase, "resident_B")) != {int(stats[key, method, -1, phase]["resident_B"])}:
                    raise ValueError(f"{key}/{method}: resident memory differs across runs")
                r[tag + "_ns_per_request"] = median(values(phase, "query_ns")) / n
            build = values(0, "build_ns")
            r["build_ns"] = median(build)
            r["first_total_ns"] = median(b + q for b, q in zip(build, values(0, "query_ns")))
            r["resident_B"] = max(values(0, "resident_B") + values(1, "resident_B"))
            summary.append(r)
    return summary, rounds, stats


def aggregate(work, out):
    protocol = read(work / "protocol.json")
    verify(work / "arrival", protocol["binary_sha256"])
    verify(OUT / "native-manifest.json", protocol["inputs_sha256"])
    timings, diagnostic = [], []
    for item in tasks():
        tags = {k: item[k] for k in KEY}
        for line in path(work, item).read_text().splitlines():
            fields = line.split("\t")
            is_diag = fields[1] == "-1"
            row = dict(zip(DIAG if is_diag else ROUND, fields, strict=True))
            (diagnostic if is_diag else timings).append({**tags, **row})
    summary, _, _ = summarize(timings, diagnostic)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in zip((*FILES, "arrival-summary.tsv"), (timings, diagnostic, summary)):
        write(out / name, rows)
    protocol["tables_sha256"] = {p: digest(out / p) for p in (*FILES, "arrival-summary.tsv")}
    protocol["schedule"] = "Fresh process per stream, round and method. Cyclic rotation. Cold build, first pass, identical replay. Round -1 records diagnostics only."
    protocol["checks"] = "Each pass compares each answer after timing. Diagnostics also check the unresolved flag at each position against original < k and original < deleted."
    write_evidence(out / "arrival-manifest.json", protocol)


def audit(out):
    info = read(out / "arrival-manifest.json")
    verify(OUT / "native-manifest.json", info["inputs_sha256"])
    verify(OUT / "native-first-arrival.tsv", read(OUT / "native-manifest.json")["tables_sha256"]["native-first-arrival.tsv"])
    for name, sha in info["tables_sha256"].items():
        verify(out / name, sha)
    summary, rounds, diag = summarize(*(records(out / name) for name in FILES))
    if [{k: str(v) for k, v in r.items()} for r in summary] != records(out / "arrival-summary.tsv"):
        raise ValueError("summary mismatch")
    print(f"{len(summary)} stream-methods, {sum(int(r['queries']) for r in summary)*12} checked answers")
    groups = [summary[i:i+len(METHODS)] for i in range(0, len(summary), len(METHODS))]
    for field in ("build_ns", "first_ns_per_request", "replay_ns_per_request", "first_total_ns"):
        print(field, {m: sum(all(r[field] < t[field] for t in group if t['method'] != m)
                               for group in groups for r in group if r["method"] == m) for m in METHODS})

    cells = {(stream_key(r), r["method"]): r for r in summary}
    keys = [stream_key(item) for item in tasks()]
    active = [k for k in keys if int(diag[k, "adaptive", -1, 0]["roots"])]
    for phase in (0, 1):
        print("pass", phase, "scans", {
            m: sum(int(diag[k, m, -1, phase]["scans"]) for k in keys) for m in METHODS[2:]})
    for name, subset in (("fallback", active), ("without Wiki", [k for k in active if k[0] != ACTIVE]),
                         ("without Wiki and email group 2 prior", [k for k in active if k[0] != ACTIVE
                            and k[:3] != (PRIOR, "email-Eu-core", "2")])):
        for ref in METHODS[:-1] if name == "fallback" else ["endpoint"]:
            for field in ("first_ns_per_request", "replay_ns_per_request", "first_total_ns"):
                ratios = [cells[k, ref][field] / cells[k, "adaptive"][field] for k in subset]
                print(name, field, ref, "over adaptive", sum(x > 1 for x in ratios), "/", len(ratios),
                      "median", round(median(ratios), 4))
    print("Adaptive faster than endpoint in all five first passes", sum(
        all(int(rounds[k, "adaptive", i, 0]["query_ns"]) < int(rounds[k, "endpoint", i, 0]["query_ns"])
            for i in range(5)) for k in active))


if __name__ == "__main__":
    args = replay_args(__doc__, WORK, OUT)
    if args.action == "run":
        run(args)
    if args.action != "verify":
        aggregate(args.work, args.out)
    audit(args.out)
