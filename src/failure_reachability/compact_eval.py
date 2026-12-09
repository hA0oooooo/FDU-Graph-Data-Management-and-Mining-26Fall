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
                      REPEATS, REQUESTS, ROOT, input_identity, inputs, publish, read_rows, run_identity)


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
        row["status"] == "verified" and int(row["cold_repeats"]) == REPEATS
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


def summarize(results, cells, output):
    coverage, cold, hot = [], [], []
    for graph, profile in cells:
        status = results.get((graph, profile), "pending")
        coverage.append(dict(graph=graph, profile=profile, status=status,
                             methods=len(METHODS), queries=REQUESTS))
        if status != "verified":
            continue
        path = cell_path(graph, profile, output)
        cold.extend(dict(graph=graph, **row) for row in read_rows(path / "summary.tsv"))
        hot.extend(dict(graph=graph, **row) for row in read_rows(path / "pareto.tsv"))
    publish(output / "coverage.tsv", coverage)
    publish(output / "summary.tsv", cold)
    publish(output / "pareto.tsv", hot)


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
    parser.add_argument("--graph", choices=GRAPHS)
    parser.add_argument("--profile", choices=PROFILES)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == OUTPUT or OUTPUT in output.parents:
        parser.error("choose a separate --output for the new measurements")
    cells = tuple(product((args.graph,) if args.graph else GRAPHS,
                          (args.profile,) if args.profile else PROFILES))
    if not args.esti.is_file():
        parser.error("build the ESTI adapter with src/baselines/esti/fault_filter.py")
    library = args.esti.resolve()
    runner = run_identity(library)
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
        summarize(results, cells, output)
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
                summarize(results, cells, output)
        good = sum(status == "verified" for status in results.values())
        print(f"{good}/{len(results)} groups verified", flush=True)
        return 0 if good == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
