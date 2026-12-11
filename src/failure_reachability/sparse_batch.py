"""Measure cold and reused construction in the same frozen source order."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import itertools
import json
import os
from pathlib import Path
from statistics import median
import subprocess

HERE = Path("src/failure_reachability")
OUT = Path("output/failure-reachability/bounded-build")
METHODS = ("direct-cold", "direct-reuse", "bounded-cold")


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read(path):
    with path.open() as file:
        return list(csv.DictReader(file, delimiter="\t"))


def write(path, rows):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, rows[0].keys(), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def sources(spec):
    return [row["source"] for row in spec["selected"]]


def source_hash(ids):
    return hashlib.sha256("".join(f"{s}\n" for s in ids).encode()).hexdigest()


def summary(data, book):
    graphs = book["graphs"]
    rounds = book["rounds"]
    expected = set(itertools.product(graphs, range(-1, rounds), METHODS))
    cells = {(r["graph"], int(r["round"]), r["method"]): r for r in data}
    if set(cells) != expected or len(cells) != len(data):
        raise ValueError("incomplete or repeated batches")
    result = []
    for g, spec in graphs.items():
        ids = sources(spec)
        sig = cells[g, -1, METHODS[0]]["signatures"].split(",")
        if len(sig) != len(ids) or any(not s.isdecimal() for s in sig):
            raise ValueError(f"{g} diagnostic source count")
        raw = [r for r in data if r["graph"] == g]
        if any(r["source_order_sha256"] != source_hash(ids) for r in raw) or len({r["row_bytes_sum"] for r in raw}) != 1:
            raise ValueError(f"{g} order or index size")
        for r in raw:
            trial = int(r["round"])
            if METHODS[(trial+1+int(r["order"])+ids[0]%3)%3] != r["method"]:
                raise ValueError(f"{g} method rotation")
            if trial < 0:
                if r["signatures"].split(",") != sig or int(r["wall_ns"]) or int(r["first_ns"]):
                    raise ValueError(f"{g} record mismatch")
            elif not (0 < int(r["first_ns"]) < int(r["wall_ns"])) or r["signatures"]:
                raise ValueError(f"{g} invalid timing")
        times = {m:[int(cells[g, i, m]["wall_ns"]) for i in range(rounds)] for m in METHODS}
        row = dict(graph=g, sources=len(ids))
        for m in METHODS:
            row[m+"_ms"] = f"{median(times[m])/1e6:.4f}"
        for a,b in ((1,0),(2,0),(2,1)):
            ratios = [x/y for x,y in zip(times[METHODS[a]],times[METHODS[b]])]
            key = METHODS[a]+"_over_"+METHODS[b]
            row[key] = f"{median(ratios):.5f}"
            row[key+"_wins"] = sum(x < 1 for x in ratios)
        result.append(row)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest",type=Path,default=OUT/"inputs.json")
    parser.add_argument("--output",type=Path,default=OUT)
    parser.add_argument("--work",type=Path,default=Path("cache/failure-reachability/bounded-build/batch"))
    parser.add_argument("--cpus",type=int,nargs="+",default=[14,15,17])
    parser.add_argument("--audit",action="store_true")
    args = parser.parse_args()
    book = json.loads(args.manifest.read_text())
    public = args.output
    raw = public/"batch-rounds.tsv"
    table = public/"batch-summary.tsv"
    receipt = public/"batch-verification.json"
    if args.audit:
        actual = summary(read(raw), book)
        expected = [{k:str(v) for k,v in r.items()} for r in actual]
        meta = json.loads(receipt.read_text())
        if (read(table) != expected or digest(args.manifest) != meta["inputs_sha256"] or
            digest(raw) != meta["rounds_sha256"] or digest(table) != meta["summary_sha256"] or
            any(digest(Path(p)) != d for p,d in meta["source_sha256"].items())):
            raise ValueError("batch audit failed")
        print("Verified batch coverage, signatures, timing, source order and paired summaries")
        return
    if any(p.exists() for p in (raw,table,receipt)):
        parser.error("choose a fresh --output for a rerun")
    cores = args.cpus
    if (not set(cores) <= os.sched_getaffinity(0) or len(cores) != len({
        Path(f"/sys/devices/system/cpu/cpu{i}/topology/thread_siblings_list").read_text() for i in cores})):
        parser.error("choose distinct allowed physical cores")
    work = args.work
    work.mkdir(parents=True,exist_ok=True)
    public.mkdir(parents=True,exist_ok=True)
    src = HERE/"sparse_batch.cpp"
    exe = work/"batch"
    flags = book["compiler_flags"]
    subprocess.run(["g++", *flags, src, "-o", exe], check=True)
    deps = subprocess.check_output(["g++","-MM",*flags,src],text=True).replace("\\\n"," ").split(":",1)[1].split()
    files = {str(Path(os.path.normpath(p))) for p in [*deps, __file__]}
    files = {os.path.relpath(p) for p in files}
    def lane(cpu, jobs):
        completed = []
        for g,spec in jobs:
            edges = Path("dataset/prepared")/(g+".edges")
            if digest(edges) != spec["edges_sha256"]:
                raise ValueError(f"{g} graph fingerprint mismatch")
            dest = work/(g+".tsv")
            ids = sources(spec)
            subprocess.run(["taskset","-c",str(cpu),"prlimit",f"--as={book['byte_limit']}","--",
                            exe,str(spec["nodes"]),edges,str(book["hops"]),str(book["rounds"]),dest,
                            *map(str,ids)],check=True)
            completed.extend(dict(graph=g,source_order_sha256=source_hash(ids),**r) for r in read(dest))
        return completed
    jobs = list(book["graphs"].items())
    with ThreadPoolExecutor(max_workers=len(cores)) as pool:
        futures = [pool.submit(lane, cpu, jobs[i::len(cores)]) for i,cpu in enumerate(cores)]
        data = [r for job in futures for r in job.result()]
    data.sort(key=lambda r:(r["graph"],int(r["round"]),int(r["order"])))
    rows = summary(data,book)
    write(raw,data)
    write(table,rows)
    meta = dict(inputs_sha256=digest(args.manifest), rounds_sha256=digest(raw), summary_sha256=digest(table),
                source_sha256={p:digest(Path(p)) for p in sorted(files)},
                binary_sha256=digest(exe), compiler=subprocess.check_output(["g++","--version"],text=True).splitlines()[0],
                flags=flags, worker_cores=len(cores), per_job_bytes=book["byte_limit"],
                method_order="rotate by round and first source; separate process per method-batch",
                timing="first source through release of final row and workspace, graph loading excluded",
                sources=sum(len(sources(x)) for x in book["graphs"].values()), graphs=len(rows),
                rounds=book["rounds"], finished_batches=len(data)-3*len(rows))
    receipt.write_text(json.dumps(meta,indent=2)+"\n")

if __name__ == "__main__":
    main()
