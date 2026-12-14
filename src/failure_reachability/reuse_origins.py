"""Attribute retained Demand bounds to their original producing requests."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess

from arrival_replay import compile_runner, replay_args, stream_key, tasks, verified_stream
from native_archive import OUT, read
from review_eval import MEMORY, digest, records
from showcase_cross import write_evidence
from space_diagnostics import BASE, KEY, verify, write

RESULTS = OUT.parent / "adaptive"
WORK = BASE / "origins"
TABLE = "origins.tsv"
EXAMPLES = "origins-examples.tsv"
TOTALS = "origins-summary.tsv"
META = "origins.json"
ARMS = ("original", "unique-quad", "unique-triple", "multi-target", "multi-k", "one-per-source-edge", "one-per-edge")
HITS = tuple("_".join(t) for t in product(("within", "repeat", "diff_k", "diff_target"),
                                           ("no", "yes"), ("root", "sub")))
FIELDS = ("arm", "requests", "faults", "unresolved", "yes", "requests_reusing",
          "local_scans", "negative_scans", "positive_scans", "persistent_scans", *HITS)
WITNESS = ("arm", "positive", "source", "failed", "state", "writer_position", "writer_target",
           "writer_k", "bound", "reader_position", "reader_target", "reader_k", "budget")
REFERENCE = ("native-manifest.json", "arrival-reuse.tsv", "native-first-arrival.tsv")


def run(args):
    work = args.work
    inputs = {p: digest(OUT / p) for p in REFERENCE}
    exe = compile_runner(args, "reuse_origins.cpp", "probe", inputs)
    batches = defaultdict(list)
    streams = tasks()
    for item in streams:
        _, flow = verified_stream(args, item)
        batches[item["graph"]].append(flow)

    def worker(i):
        cpu = args.cpus[i]
        for graph in list(batches)[i::len(args.cpus)]:
            edges = Path(f"dataset/prepared/{graph}.edges")
            sha = digest(edges)
            if any(x["graph_sha256"] != sha for x in streams if x["graph"] == graph):
                raise ValueError("graph digest mismatch")
            n = read(Path(f"dataset/frozen/{graph}.json"))["nodes"]
            with (work / f"{graph}.tsv").open("w") as f:
                subprocess.run(["taskset", "-c", str(cpu), "prlimit", f"--as={MEMORY}", "--",
                                exe, str(n), edges, *batches[graph]], stdout=f, check=True)
            print(graph, "verified", flush=True)
    with ThreadPoolExecutor(len(args.cpus)) as pool:
        list(pool.map(worker, range(len(args.cpus))))


THRESHOLD = OUT.parent / "threshold"
SOURCES = "origins-sources.tsv"
INPUTS = ("cases.tsv", "streams.tsv", "sources.json", "query.json")


def source_samples(work, cpus):
    verify(THRESHOLD / "cases.tsv", read(THRESHOLD / "query.json")["outputs"]["cases.tsv"])
    source_book = read(THRESHOLD / "sources.json")
    groups = defaultdict(dict)
    for row in records(THRESHOLD / "cases.tsv"):
        if row["warm"] == "0":
            groups[row["graph"]].setdefault(row["source"], []).append(row)
    exe = work / "probe"
    verify(exe, read(work / "protocol.json")["binary_sha256"])

    def worker(i):
        for graph in list(groups)[i::len(cpus)]:
            edges = Path(f"dataset/prepared/{graph}.edges")
            verify(edges, source_book[graph]["sha256"])
            with TemporaryDirectory(dir=work) as tmp:
                inputs = []
                for s, sample in groups[graph].items():
                    path = Path(tmp) / s
                    cols = ("source", "target", "k", "edge", "tail", "head", "d", "r")
                    write(path, [{k: r[k] for k in cols} for r in sample])
                    inputs.append(path)
                with (work / f"{graph}-sources.tsv").open("w") as f:
                    subprocess.run(["taskset", "-c", str(cpus[i]), "prlimit", f"--as={MEMORY}", "--",
                                    exe, str(source_book[graph]["nodes"]), edges, *inputs], stdout=f, check=True)

    with ThreadPoolExecutor(len(cpus)) as pool:
        list(pool.map(worker, range(len(cpus))))


def collect(work, out):
    meta = read(work / "protocol.json")
    verify(work / "probe", meta["binary_sha256"])
    groups = defaultdict(list)
    for row in tasks():
        groups[row["graph"]].append(stream_key(row))
    rows, examples = [], []
    for graph, keys in groups.items():
        for line in (work / f"{graph}.tsv").read_text().splitlines():
            kind, i, *fields = line.split("\t")
            cols = FIELDS if kind == "T" else WITNESS
            item = dict(zip(KEY, keys[int(i)]))
            item.update(zip(cols, fields, strict=True))
            (rows if kind == "T" else examples).append(item)
    totals = summarize(rows, examples)
    samples = []
    tags = defaultdict(dict)
    for r in records(THRESHOLD / "cases.tsv"):
        if r["warm"] == "0":
            tags[r["graph"]][r["source"]] = True
    for graph, ids in tags.items():
        for line in (work / f"{graph}-sources.tsv").read_text().splitlines():
            kind, i, arm, *fields = line.split("\t")
            if kind == "T" and arm == "original":
                item = dict(graph=graph, source=list(ids)[int(i)])
                item.update(zip(FIELDS[1:], fields, strict=True))
                samples.append(item)
    check_sources(samples)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in ((TABLE, rows), (EXAMPLES, examples), (TOTALS, totals)):
        write(out / name, data)
    write(out / SOURCES, samples)
    meta["sources_sha256"] = {name: digest(THRESHOLD / name) for name in INPUTS}
    meta["tables_sha256"] = {name: digest(out / name) for name in (TABLE, EXAMPLES, TOTALS, SOURCES)}
    meta["origin"] = "First writer of each current strict bound after eviction. Classify by request ID, then original target, then k. Root/sub denotes where the proof is read."
    meta["verification"] = "Every trace policy and stock Demand checked against frozen answers. Persistent trace checked against stock roots, expansions, scans, hits, shared counts per input and selection."
    write_evidence(out / META, meta)


def hits(row, category="", sign="", layer=""):
    return sum(int(row[col]) for col in HITS if col.startswith(category) and
               (not sign or f"_{sign}_" in col) and col.endswith(layer))


def summarize(rows, examples):
    refs = {stream_key(r): r for r in records(OUT / "arrival-reuse.tsv")}
    inputs = {stream_key(r): r for r in records(OUT / "native-first-arrival.tsv")}
    if set(refs) != set(inputs) or len(inputs) != 34:
        raise ValueError("expected 34 frozen streams")
    cells, expected = {}, set()
    for r in rows:
        key, arm = stream_key(r), r["arm"]
        if (key, arm) in cells or min(int(r[f]) for f in FIELDS[1:]) < 0:
            raise ValueError("duplicate row or negative count")
        cells[key, arm] = r
        n, faults, roots, yes, reuse = (int(r[k]) for k in FIELDS[1:6])
        if not (faults <= n and reuse <= roots <= n <= int(inputs[key]["queries"]) and yes <= n):
            raise ValueError(f"{key}/{arm}: inconsistent denominator")
        if arm == "original":
            ref, truth = refs[key], inputs[key]
            if (n != int(truth["queries"]) or roots != int(truth["fallback_yes"])+int(truth["fallback_no"])
                    or yes != int(truth["survives_shortest"])+int(truth["fallback_yes"])
                    or any(r[k] != ref[k] for k in ("local_scans", "persistent_scans"))
                    or hits(r,"within") != int(ref["within_hits"])
                    or hits(r)-hits(r,"within") != int(ref["cross_hits"])
                    or hits(r,layer="sub")-hits(r,"within",layer="sub") != int(ref["internal_cross_hits"])):
                raise ValueError(f"{key}: mismatch with previous replay")
        elif hits(r, "repeat"):
            raise ValueError("repeated quadruple after deduplication")
        if arm not in ("original", "unique-quad", "multi-k") and hits(r, "diff_k"):
            raise ValueError("repeated triple after deduplication")
        if arm in ("multi-k", "one-per-source-edge", "one-per-edge") and hits(r, "diff_target"):
            raise ValueError("unexpected target sharing")
        if arm.startswith("one-per-") and (n != faults or len({r[k] for k in FIELDS[6:10]}) != 1):
            raise ValueError("one-fault control changed the work")
        for sign in (0, 1):
            if hits(r, "diff_target", "yes" if sign else "no"):
                expected.add((key, arm, sign))
    if set(cells) != set(product(inputs, ARMS)):
        raise ValueError("incomplete streams or arms")
    for r in examples:
        key, arm, sign = stream_key(r), r["arm"], int(r["positive"])
        expected.remove((key, arm, sign))
        i, j, bound, k = (int(r[f]) for f in ("writer_position", "reader_position", "bound", "budget"))
        if (not 1 <= i < j <= int(inputs[key]["queries"]) or r["writer_target"] == r["reader_target"]
                or (k < bound if sign else k > bound)):
            raise ValueError("invalid cross-target witness")
    if expected:
        raise ValueError("missing witnesses")
    totals = []
    for arm in ARMS:
        group = [cells[k, arm] for k in inputs]
        counts = {col: sum(int(r[col]) for r in group) for col in FIELDS[1:10]}
        groups = {k: sum(hits(r,k) for r in group) for k in ("within", "repeat", "diff_k", "diff_target")}
        totals.append(dict(arm=arm, nonempty=sum(int(r["requests"])>0 for r in group),
                           support=sum(int(r["unresolved"])>0 for r in group),
                           saved_streams=sum(int(r["local_scans"])>int(r["persistent_scans"]) for r in group),
                           **counts, **groups, diff_target_yes=sum(hits(r,"diff_target","yes") for r in group),
                           saved_scans=counts["local_scans"]-counts["persistent_scans"]))
    return totals


def check_sources(samples):
    key = lambda r: (r["graph"], r["source"])
    refs = {key(r): r for r in records(THRESHOLD / "streams.tsv")
            if r["style"]=="0" and r["replay"]=="0" and r["method"]=="adaptive"}
    groups = defaultdict(list)
    for r in records(THRESHOLD / "cases.tsv"):
        if r["warm"] == "0":
            groups[key(r)].append(r)
    if len(samples) != 56 or len(refs) != 56 or set(refs) != {key(r) for r in samples}:
        raise ValueError("missing development sources")
    for r in samples:
        q = groups[key(r)]
        ref = refs[key(r)]
        if (len(q) != len({x["target"] for x in q}) or len(q) != int(r["requests"])
                or len({x["edge"] for x in q}) != int(r["faults"])
                or sum(int(x["k"]) >= int(x["r"]) for x in q) != int(r["yes"])
                or hits(r, "repeat") or hits(r, "diff_k")
                or hits(r) != int(ref["hits"]) or r["persistent_scans"] != ref["scans"]
                or r["unresolved"] != ref["roots"] or r["requests"] != ref["n"]):
            raise ValueError(f"{key(r)}: source or Demand diagnostics mismatch")


def audit(out):
    meta = read(out / META)
    for path, sha in meta["inputs_sha256"].items():
        verify(OUT / path, sha)
    for path, sha in meta["sources_sha256"].items():
        verify(THRESHOLD / path, sha)
    for path, sha in meta["tables_sha256"].items():
        verify(out / path, sha)
    rows = records(out / TABLE)
    totals = summarize(rows, records(out / EXAMPLES))
    if [{k: str(v) for k,v in r.items()} for r in totals] != records(out / TOTALS):
        raise ValueError("origin totals mismatch")
    print((out / TOTALS).read_text(), end="")
    samples = records(out / SOURCES)
    check_sources(samples)
    print("56 development sources", {k: sum(int(r[k]) for r in samples) for k in FIELDS[1:10]})
    print("cross-target hits", sum(hits(r,"diff_target") for r in samples), "positive",
          sum(hits(r,"diff_target","yes") for r in samples), "sources saved",
          sum(int(r["persistent_scans"])<int(r["local_scans"]) for r in samples))
    for omitted in ({"wiki-Talk"}, {"wiki-Talk", "email-Eu-core"}):
        kept = [r for r in rows if r["arm"] == "unique-triple" and r["graph"] not in omitted]
        print("without", sorted(omitted), "local / persistent", *(
            sum(int(r[k]) for r in kept) for k in ("local_scans", "persistent_scans")))


if __name__ == "__main__":
    args = replay_args(__doc__, WORK, RESULTS)
    if args.action == "run":
        run(args)
        source_samples(args.work, args.cpus)
    if args.action != "verify":
        collect(args.work, args.out)
    audit(args.out)
