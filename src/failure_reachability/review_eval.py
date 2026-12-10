"""Run the bounded three-graph Direct-Rank attribution and workload check."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import statistics
import subprocess

ROOT = Path(__file__).resolve().parents[2]
GRAPHS = ("email-Eu-core", "web-Google", "cit-Patents")
HERE = Path("src/failure_reachability")
FLAGS = ("-O3", "-std=c++20", "-Wall", "-Wextra", "-Werror")
REPEATS = 5
MEMORY = 8 * 1024**3
SOURCE_SEED = 6917
WORKLOAD_SEEDS = (18437, 29021)
LONG_SEEDS = (80737, 91121)


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=ROOT, check=True, **kwargs)


def output(cmd):
    return run(cmd, text=True, stdout=subprocess.PIPE).stdout.strip()


def digest(path):
    h = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(2**20), b""):
            h.update(block)
    return h.hexdigest()


def records(path):
    with path.open() as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def write_rows(path, rows):
    with path.open("w") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def freeze(graph, path):
    data = ROOT / "dataset"
    meta = json.loads((data / f"frozen/{graph}.json").read_text())
    edges = Path(f"dataset/prepared/{graph}.edges")
    pool = data / f"workloads/{graph}/benchmark-uniform.tsv"
    old = ROOT / f"output/failure-reachability/{graph}/uniform/protocol.json"
    frozen = json.loads((pool.parent / "benchmark.json").read_text())
    if digest(ROOT / edges) != meta["edges_sha256"] or \
            digest(pool) != frozen["groups"]["uniform"]["sha256"]:
        raise ValueError(f"{graph}: frozen graph or source pool hash mismatch")
    old_roots = set(json.loads(old.read_text())["roots"])
    pool_roots = {int(row["s"]) for row in records(pool)}
    roots = sorted(pool_roots - old_roots)
    if len(roots)<32 or not old_roots.issubset(pool_roots):
        raise ValueError(f"{graph}: insufficient or inconsistent source pool")
    random.Random(SOURCE_SEED).shuffle(roots)
    for i, values in enumerate((roots[:16], roots[16:32])):
        (path / f"sources-{i+1}.txt").write_text("".join(f"{v}\n" for v in values))
    return [str(meta["nodes"]), edges], meta["edges_sha256"], digest(pool), digest(old)


def process(cpu, cmd):
    run(["timeout", "-k", "5s", "120s", "taskset", "-c", str(cpu),
         "prlimit", f"--as={MEMORY}", "--", *cmd])


def check_build(path, count):
    indexed = records(path)
    diagnostic = [r for r in indexed if r["round"]=="-1"]
    if len(indexed)!=(REPEATS+1)*count or len(diagnostic)!=count or \
            len({r["digest"] for r in diagnostic})!=1 or \
            len({r["index_bytes"] for r in diagnostic})!=1 or \
            path.with_suffix(path.suffix+".failures").exists():
        raise ValueError(f"{path.name}: unequal index content or incomplete comparison")


def check_query(path):
    rows = records(path)
    for count in {r["queries"] for r in rows}:
        subset = [r for r in rows if r["queries"]==count]
        expected = 4 if "-hot.tsv" in path.name else 5
        if len(subset)!=REPEATS*expected or len({(r["round"], r["method"]) for r in subset})!=len(subset):
            raise ValueError(f"{path.name}: incomplete query cell")
    if not rows or path.with_suffix(path.suffix+".failures").exists():
        raise ValueError(f"{path.name}: failed query cell")


def experiment(engine, out, graph, cpu):
    path = out / graph
    path.mkdir()
    args, graph_sha, pool_sha, old_sha = freeze(graph, path)
    receipt = dict(graph_sha256=graph_sha, source_pool_sha256=pool_sha, anchor_protocol_sha256=old_sha,
                   cpu=cpu, groups=[])
    for slot, seed in enumerate(WORKLOAD_SEEDS, 1):
        sources = path / f"sources-{slot}.txt"
        build = path / f"build-{slot}.tsv"
        base = path / f"workload-{slot}"
        process(cpu, [engine["build"], *args, sources, build, str(REPEATS), "7"])
        check_build(build, 7)
        process(cpu, [engine["queries"], *args, sources, "6", str(seed), base, "generate", "80"])
        profiles = ("natural", "flip-0", "flip-25", "flip-50", "repeated")
        for name in profiles:
            source = base / f"{name}.tsv"
            if not source.is_file():
                continue
            modes = ("measure", "hot") if name in ("natural", "flip-50") else ("measure",)
            for mode in modes:
                result = path / f"query-{slot}-{name}{'-hot' if mode=='hot' else ''}.tsv"
                process(cpu, [engine["queries"], *args, sources, "6", source, result, mode, str(REPEATS)])
                check_query(result)
        long_source = base / "natural-long.tsv"
        long_path = path / f"long-{slot}"
        process(cpu, [engine["queries"], *args, sources, "6", str(LONG_SEEDS[slot-1]),
                      long_path, "generate", "640"])
        (long_path / "natural.tsv").replace(long_source)
        (long_path / "pools.tsv").unlink()
        long_path.rmdir()
        result = path / f"query-{slot}-natural-long.tsv"
        process(cpu, [engine["queries"], *args, sources, "6", long_source,
                      result, "measure", str(REPEATS)])
        check_query(result)
        receipt["groups"].append(dict(source_sha256=digest(sources), seed=seed,
            long_seed=LONG_SEEDS[slot-1], workload={
            p.name: digest(p) for p in sorted(base.glob("*.tsv"))}))
        print(f"{graph} source group {slot} verified", flush=True)

    if graph=="email-Eu-core" or graph=="web-Google":
        src1, src2 = [path / f"sources-{slot}.txt" for slot in (1, 2)]
        source_order = [int(s) for s in (src1.read_text()+src2.read_text()).split()]
        queries = [q for slot in (1, 2) for q in records(path / f"workload-{slot}/natural.tsv")
                   if q["k"]=="2"]
        random.Random(7469).shuffle(queries)
        slices = [(6, n) for n in (1, 4, 12, 32)] + [(2, 12), (4, 12)]
        hashes = {}
        for cap, n in slices:
            name=f"h{cap}-s{n}"
            sources = path / f"sources-{name}.txt"
            subset=source_order[:n]
            sources.write_text("".join(f"{s}\n" for s in subset))
            included = set(subset)
            batch = [q for q in queries if int(q["source"]) in included]
            source = path / f"input-{name}.tsv"
            write_rows(source, batch)
            result = path / f"sensitivity-{name}.tsv"
            process(cpu, [engine["queries"], *args, sources, str(cap), source,
                          result, "measure", str(REPEATS)])
            check_query(result)
            hashes[name]=[digest(sources),digest(source)]
        if len({hashes[f"h{h}-s12"][1] for h in (2,4,6)})!=1:
            raise ValueError("radius comparison inputs differ")
        receipt["sensitivity"] = hashes
    (path / "receipt.json").write_text(json.dumps(receipt, indent=2)+"\n")


def summarize(out):
    builds, queries, classes = [], [], []
    median = lambda rows, key: statistics.median(int(r[key]) for r in rows)
    for path in sorted(p for p in out.iterdir() if p.is_dir()):
        for inp in sorted(path.glob("build-*.tsv")):
            data = records(inp)
            for method in sorted({r["method"] for r in data}):
                rows = [r for r in data if r["method"]==method and r["round"]!="-1"]
                diag = next(r for r in data if r["method"]==method and r["round"]=="-1")
                builds.append(dict(graph=path.name, group=inp.stem.removeprefix("build-"), method=method,
                    build_ns=median(rows, "build_ns"), paired_ns=",".join(r["build_ns"] for r in rows),
                    peak_kib=max(int(r["peak_kib"]) for r in rows), index_bytes=rows[0]["index_bytes"],
                    replacement_ns=median(rows, "replacement_ns"), conversion_ns=median(rows, "conversion_ns"),
                    **{k:diag[k] for k in ("digest","init_ns","propagate_ns","sort_ns","encode_ns","reset_ns",
                      "reached","activations","changes","scans","merges","empty")}))
        for inp in sorted(path.glob("workload-*/*.tsv")):
            if inp.stem=="pools":
                continue
            data=records(inp)
            for n in sorted({min(len(data),100), min(len(data),1000), min(len(data),10000), len(data)}):
                rows = data[:n]
                original_no=unchanged=stretch=flip=0
                for r in rows:
                    d, after, k=map(int,(r["original"],r["deleted"],r["k"]))
                    if d>k: original_no+=1
                    elif d==after: unchanged+=1
                    elif after<=k: stretch+=1
                    else: flip+=1
                keys = {(r["source"],r["failed"]) for r in rows}
                unique = {(r["source"],r["target"],r["k"],r["failed"]) for r in rows}
                classes.append(dict(graph=path.name, group=inp.parent.name.removeprefix("workload-"),
                   profile=inp.stem, queries=n, original_no=original_no, unchanged=unchanged,
                   stretch=stretch, flip=flip, distinct=len(unique), fault_keys=len(keys)))
        for inp in sorted(path.glob("query-*.tsv"))+sorted(path.glob("sensitivity-*.tsv")):
            data = records(inp)
            for method, n in sorted({(r["method"],int(r["queries"])) for r in data}):
                rows = [r for r in data if r["method"]==method and int(r["queries"])==n]
                queries.append(dict(graph=path.name, cell=inp.stem, method=method, queries=n,
                    build_ns=median(rows,"build_ns"), query_ns=median(rows,"query_ns"),
                    total_ns=statistics.median(int(r["build_ns"])+int(r["query_ns"]) for r in rows),
                    index_bytes=median(rows,"index_bytes"), workspace_bytes=median(rows,"workspace_bytes"),
                    peak_kib=max(int(r["peak_kib"]) for r in rows), warmup=rows[0]["warmup"]))
    write_rows(out / "build-summary.tsv",builds)
    write_rows(out / "query-summary.tsv",queries)
    write_rows(out / "classes.tsv",classes)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpus", nargs=3, type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    a=parser.parse_args()
    if len(set(a.cpus))!=3 or not set(a.cpus).issubset(os.sched_getaffinity(0)):
        parser.error("choose three usable independent physical CPUs")
    sibling_sets = {Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list")
                    .read_text().strip() for cpu in a.cpus}
    if len(sibling_sets)!=3:
        parser.error("choose CPUs on distinct physical cores")
    out=a.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    engine={}
    sources=[HERE / "review_eval.py", HERE / "replacement_layout.hpp", HERE / "rank.hpp", HERE / "compact.hpp", HERE / "algorithm.hpp",
             Path("src/benchmark/graph.hpp"), Path("src/baselines/failure/replacement.hpp"),
             Path("src/baselines/failure/subtree.hpp")]
    for name in ("build","queries"):
        source=HERE / f"review_{name}.cpp"
        sources.append(source)
        exe=out / f"review-{name}"
        run(["g++", *FLAGS, source, "-o", exe])
        engine[name]=exe
    snapshots=out / "source"
    for relative in sources:
        p=snapshots / relative
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes((ROOT / relative).read_bytes())
    cpuinfo=Path("/proc/cpuinfo").read_text().splitlines()
    receipt=dict(base_commit=output(["git","rev-parse","HEAD"]), git_diff=output(["git","status","--short"]),
        compiler=output(["g++","--version"]).splitlines()[0], flags=FLAGS, cpus=a.cpus,
        cpu_model=next(l.split(":",1)[1].strip() for l in cpuinfo if l.startswith("model name")),
        threads_per_process=1, max_address_space_bytes=MEMORY, repeats=REPEATS,
        source_seed=SOURCE_SEED, workload_seeds=WORKLOAD_SEEDS, long_seeds=LONG_SEEDS,
        source_sha256={str(p):digest(ROOT/p) for p in sources},
        binary_sha256={name:digest(x) for name,x in engine.items()})
    (out / "receipt.json").write_text(json.dumps(receipt,indent=2)+"\n")
    with ThreadPoolExecutor(max_workers=3) as executor:
        jobs=[executor.submit(experiment, engine, out, graph, cpu) for graph,cpu in zip(GRAPHS,a.cpus)]
        for job in jobs:
            job.result()
    for name in ("chain","diamonds","hub","bridge"):
        path=out / f"synthetic-{name}"
        path.mkdir()
        src=path / "sources.txt"
        src.write_text("".join(f"{256*i+1}\n" for i in range(16)))
        result=path / "build-1.tsv"
        process(a.cpus[0],[engine["build"],"synthetic",name,src,result,str(REPEATS),"7"])
        check_build(result,7)
    summarize(out)
    (out / "verified").touch()


if __name__=="__main__":
    main()
