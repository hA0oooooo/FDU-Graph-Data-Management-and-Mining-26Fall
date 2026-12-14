"""Run and resume the short-workload single-edge-failure comparison."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
from itertools import product
import json
import os
from pathlib import Path
from queue import SimpleQueue
import shutil
import subprocess
import sys
from time import monotonic

from lifetime import (BATCHES, BATCH_SIZE, CACHE, GRAPHS, HERE, METHODS, OUTPUT, PROFILES,
                      REPEATS, REQUESTS, ROOT, input_identity, inputs, paired_summaries, publish, read_rows, run_identity)


def cell_path(graph, profile, output):
    return output / graph / profile


def verified(path, graph, profile, memory, identity):
    coverage = path / "coverage.tsv"
    if not coverage.is_file():
        return False
    protocol = json.loads((path / "protocol.json").read_text())
    if (protocol["graph"], protocol["profiles"], protocol["replacement_methods"],
            protocol["batches"], protocol["batch_size"], protocol["repeats"],
            protocol["balanced_sources"], protocol["memory_cap_bytes"]) != (
            graph, [profile], list(METHODS), BATCHES, BATCH_SIZE, REPEATS,
            True, memory * 1024**3):
        return False
    if not protocol.get("binary_sha256") or any(protocol.get(k)!=v for k,v in identity.items()):
        return False
    rows = read_rows(coverage)
    return len(rows) == len(METHODS) and {row["method"] for row in rows} == set(METHODS) and all(
        row["profile"] == profile and row["status"] == "verified" and int(row["cold_repeats"]) == REPEATS
        and int(row["hot_repeats"]) == REPEATS and int(row["queries"]) == REQUESTS
        for row in rows
    )


def run_cell(graph, profile, cpu, library, memory, output, identity):
    path = cell_path(graph, profile, output)
    if verified(path, graph, profile, memory, identity):
        return "verified"
    temporary = CACHE / "working" / graph / profile
    log = CACHE / "logs" / graph / f"{profile}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    candidate = temporary / graph / "lifetime"
    started = monotonic()
    status = "execution-failed"
    for attempt in range(1, 3):
        if temporary.exists():
            shutil.rmtree(temporary)
        with log.open("w" if attempt == 1 else "a") as handle:
            print(f"attempt {attempt}", file=handle, flush=True)
            result = subprocess.run([
                sys.executable, str(HERE / "lifetime.py"), "--cpu", str(cpu),
                "--graph", graph, "--profile", profile, "--esti", str(library),
                "--memory-gib", str(memory), "--output", str(temporary),
            ], stdout=handle, stderr=subprocess.STDOUT)
        if result.returncode == 0:
            if verified(candidate, graph, profile, memory, identity):
                if path.exists():
                    shutil.rmtree(path)
                path.parent.mkdir(parents=True, exist_ok=True)
                candidate.replace(path)
                shutil.rmtree(temporary)
                status = "verified"
                break
            failures = candidate / "failures.tsv"
            if failures.is_file() and any(row["status"] == "allocation-failed" for row in read_rows(failures)):
                status = "allocation-failed"
                break
    print(f"{graph} {profile} {status} {monotonic() - started:.1f}s", flush=True)
    return status


def summarize(results, data, output):
    coverage, cold, hot = [], [], []
    for graph, profile in product(GRAPHS, PROFILES):
        path = cell_path(graph, profile, data)
        status = results.get((graph, profile))
        if status is None:
            if not (path / "coverage.tsv").is_file():
                continue
            records = read_rows(path / "coverage.tsv")
            complete = (len(records) == len(METHODS) and {r["method"] for r in records} == set(METHODS)
                        and all(r["profile"] == profile and r["status"] == "verified" and
                                int(r["queries"]) == REQUESTS and
                                int(r["hot_repeats"]) == int(r["cold_repeats"]) == REPEATS for r in records))
            status = "verified" if complete else "incomplete"
        coverage.append(dict(graph=graph, profile=profile, status=status,
                             methods=len(METHODS), queries=REQUESTS))
        if status == "verified":
            cold_rows, hot_rows = paired_summaries(path, profile)
            cold.extend(dict(graph=graph, **r) for r in cold_rows)
            hot.extend(dict(graph=graph, **r) for r in hot_rows)
    if not coverage:
        raise ValueError(f"{data}: no measured graph/profile cells")
    for name, rows in (("coverage.tsv", coverage), ("summary.tsv", cold), ("pareto.tsv", hot)):
        if rows:
            publish(output / name, rows)
        else:
            (output / name).unlink(missing_ok=True)


def validate_complete(data):
    """Check the full paired design against independently regenerated streams."""
    ledger = read_rows(data / "coverage.tsv")
    expected = set(product(GRAPHS, PROFILES))
    results = {(r["graph"], r["profile"]): r["status"] for r in ledger}
    if (len(ledger) != len(expected) or set(results) != expected
            or any(r["status"] != "verified" or int(r["methods"]) != len(METHODS)
                   or int(r["queries"]) != REQUESTS for r in ledger)):
        raise ValueError(f"{data}: missing, duplicate or unverified short cells")
    records = read_rows(OUTPUT / "short-truth.tsv")
    truth = {(r["graph"], r["profile"]): r for r in records}
    if set(truth) != expected or len(records) != len(expected):
        raise ValueError("incomplete forward truth ledger")
    version = None
    for graph, profile in product(GRAPHS, PROFILES):
        cell = cell_path(graph, profile, data)
        protocol = json.loads((cell / "protocol.json").read_text())
        ref = truth[graph, profile]
        required = dict(graph=graph, profiles=[profile], replacement_methods=list(METHODS),
                        batches=BATCHES, batch_size=BATCH_SIZE, repeats=REPEATS, threads=1,
                        balanced_sources=True, source_seed=317, warmup_seed_offset=15000,
                        warmup_batches=BATCHES, roots=list(map(int, ref["roots"].split(","))),
                        graph_sha256=ref["graph_sha256"], workload_sha256=ref["workload_sha256"])
        if any(protocol.get(k) != v for k, v in required.items()):
            raise ValueError(f"{cell}: input or protocol mismatch")
        current = [protocol[k] for k in ("compiler", "compiler_flags", "memory_cap_bytes", "code", "esti_filter")]
        current.append(protocol.get("binary_sha256"))
        if version is not None and current != version:
            raise ValueError(f"{cell}: inconsistent build or resource settings")
        version = current
        row, = read_rows(cell / "workloads.tsv")
        if (row["profile"] != profile or int(row["requests"]) != REQUESTS
                or any(int(ref[f"{phase}_checked"]) != REQUESTS for phase in ("cold", "warm"))
                or any(row[k] != ref[k] for k in ("cold_requests_sha256", "cold_answers_sha256",
                                                 "warm_requests_sha256", "warm_answers_sha256"))):
            raise ValueError(f"{cell}: workload or truth mismatch")
        if (cell / "coverage.tsv").exists():
            methods = read_rows(cell / "coverage.tsv")
            if (len(methods) != len(METHODS) or {r["method"] for r in methods} != set(METHODS)
                    or any(r["status"] != "verified" or r["profile"] != profile
                           or int(r["queries"]) != REQUESTS or int(r["hot_repeats"]) != REPEATS
                           or int(r["cold_repeats"]) != REPEATS for r in methods)):
                raise ValueError(f"{cell}: incomplete method coverage")
    return results


def physical_cpus():
    cores = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        topology = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        core = (topology / "thread_siblings_list").read_text().strip()
        cores.setdefault(core, cpu)
    return list(cores.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--memory-gib", type=int, choices=(48, 96), default=48)
    parser.add_argument("--esti", type=Path, default=ROOT / "cache/esti/libesti-fault.so")
    parser.add_argument("--output", type=Path, default=CACHE / "run",
                        help="write a separate reproduction run")
    parser.add_argument("--summarize-from", type=Path, metavar="MEASURED_DIR",
                        help="rebuild aggregate tables from per-cell checked rounds without rerunning experiments")
    parser.add_argument("--graph", choices=GRAPHS)
    parser.add_argument("--profile", choices=PROFILES)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == OUTPUT or OUTPUT in output.parents:
        parser.error("choose a separate --output for the new measurements")
    if args.summarize_from:
        if args.graph or args.profile:
            parser.error("--summarize-from includes every recorded cell")
        output.mkdir(parents=True, exist_ok=True)
        data = args.summarize_from.resolve()
        results = validate_complete(data)
        summarize(results, data, output)
        return 0
    cells = tuple(product((args.graph,) if args.graph else GRAPHS,
                          (args.profile,) if args.profile else PROFILES))
    if not args.esti.is_file():
        parser.error("build the ESTI adapter with src/baselines/esti/fault_filter.py")
    library = args.esti.resolve()
    runner = run_identity(library)
    for graph, profile in product(GRAPHS, PROFILES):
        previous = cell_path(graph, profile, output) / "protocol.json"
        if (graph, profile) not in cells and previous.is_file():
            recorded = json.loads(previous.read_text())
            if (any(recorded.get(k) != v for k, v in runner.items())
                    or recorded["memory_cap_bytes"] != args.memory_gib * 1024**3):
                parser.error("existing cells have another protocol; use a fresh output directory")
    identities = {}
    for graph in dict.fromkeys(graph for graph, _ in cells):
        uniform, _, spec, sha = inputs(graph)
        identities[graph] = {**runner, **input_identity(uniform, spec, sha)}
    allowance = next(int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
                     if line.startswith("MemAvailable:")) // 1024**2
    cpus = physical_cpus()[:min(args.jobs, max(1, (allowance - 32) // args.memory_gib))]
    if not cpus:
        parser.error("--jobs must be positive")
    CACHE.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    with (CACHE / "compact.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        results = {(g, p): "verified" for g, p in cells
                   if verified(cell_path(g, p, output), g, p, args.memory_gib, identities[g])}
        remaining = [cell for cell in cells if cell not in results]
        results.update((cell, "pending") for cell in remaining)
        summarize(results, output, output)
        print(f"{len(remaining)} remaining groups, {len(cpus)} workers", flush=True)
        idle = SimpleQueue()
        for cpu in cpus:
            idle.put(cpu)

        def run(cell):
            cpu = idle.get()
            try:
                return run_cell(*cell, cpu, library, args.memory_gib, output, identities[cell[0]])
            finally:
                idle.put(cpu)

        with ThreadPoolExecutor(max_workers=len(cpus)) as pool:
            jobs = {pool.submit(run, cell): cell for cell in remaining}
            for job in as_completed(jobs):
                results[jobs[job]] = job.result()
                summarize(results, output, output)
        if len(cells) == len(GRAPHS) * len(PROFILES):
            validate_complete(output)
        good = sum(status == "verified" for status in results.values())
        print(f"{good}/{len(results)} groups verified", flush=True)
        return 0 if good == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
