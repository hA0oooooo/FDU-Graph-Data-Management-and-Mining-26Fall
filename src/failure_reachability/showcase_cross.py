"""Compare four native exact indexes on the four held-out graph topologies."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
import os
from pathlib import Path
import random
import subprocess
import time

from break_even import (
    INDEXED, check_timings, compile_run, freeze_unique, measure_input, summarize,
)
from review_eval import MEMORY, ROOT, digest, records, run, write_rows


GRAPHS = {
    "web-BerkStan": (1_000, 71291),
    "soc-Pokec": (1_000, 71323),
    "wiki-Talk": (1_000, 71347),
    "soc-LiveJournal1": (512, 71389),
}
ROUNDS = 5
WARM = 64
CAP = 6
GRAPH_BUDGET = 1_350
MEMORY_KIB = MEMORY // 1024
KEY_FIELDS = ("source", "target", "k", "failed")


def request_key(row):
    return tuple(row[field] for field in KEY_FIELDS)


def write_evidence(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def write_requests(path, rows):
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def repo_argument(value):
    if isinstance(value, Path) and value.is_absolute():
        return str(value.relative_to(ROOT))
    return str(value)


def run_limit(cpu, cmd, seconds, log):
    if seconds < 1:
        raise TimeoutError("graph budget exhausted")
    wrapped = ["timeout", "-k", "6s", f"{seconds}s", "taskset", "-c", str(cpu),
               "prlimit", f"--as={MEMORY}", "--", *cmd]
    with log.open("w") as handle:
        subprocess.run(wrapped, cwd=ROOT, check=True, stdout=handle, stderr=subprocess.STDOUT)


def freeze_graph(graph, directory, source_count, seed):
    metadata = Path(f"dataset/frozen/{graph}.json")
    graph_spec = json.loads(metadata.read_text())
    edges = Path(f"dataset/prepared/{graph}.edges")
    workload = Path(f"dataset/workloads/{graph}/benchmark-uniform.tsv")
    workload_spec = json.loads((workload.parent / "benchmark.json").read_text())
    anchor_file = Path(f"output/failure-reachability/{graph}/uniform/protocol.json")
    anchor = json.loads(anchor_file.read_text())
    edge_hash = digest(edges)
    pool_hash = digest(workload)
    if edge_hash != graph_spec["edges_sha256"] or edge_hash != anchor["graph_sha256"]:
        raise ValueError(f"{graph}: graph fingerprint mismatch")
    if pool_hash != workload_spec["groups"]["uniform"]["sha256"] or pool_hash != anchor["workload_sha256"]:
        raise ValueError(f"{graph}: source pool fingerprint mismatch")
    historical = set(anchor["roots"])
    pool = {int(row["s"]) for row in records(workload)}
    if len(historical) != 12 or len(pool) != 64 or not historical <= pool:
        raise ValueError(f"{graph}: unexpected historical source pool")
    eligible = sorted(pool - historical)
    candidates = random.Random(seed).sample(eligible, 4)
    sources = directory / "sources.txt"
    sources.write_text("".join(f"{s}\n" for s in candidates[:source_count]))
    return [str(graph_spec["nodes"]), edges, sources], {
        "graph": graph,
        "graph_sha256": edge_hash,
        "metadata_sha256": digest(metadata),
        "source_pool_sha256": pool_hash,
        "historical_protocol_sha256": digest(anchor_file),
        "source_seed": seed,
        "source_count": source_count,
        "sources": candidates[:source_count],
        "prefrozen_four_root_cohort": candidates,
        "sources_sha256": digest(sources),
    }


def freeze_pressure(raw, directory):
    selected, controls, seen, seen_control = [], [], set(), set()
    candidate_file = raw / "flip-50.tsv"
    if not candidate_file.is_file():
        return 0
    matched = records(raw / "flip-0.tsv")
    pressure = records(candidate_file)
    for request, control in zip(pressure, matched, strict=True):
        if request_key(request)[:3] != request_key(control)[:3]:
            raise ValueError("pressure and control strata are unmatched")
        key = request_key(request)
        control_key = request_key(control)
        if key in seen or control_key in seen_control:
            continue
        selected.append(request)
        controls.append(control)
        seen.add(key)
        seen_control.add(control_key)
    if selected:
        write_requests(directory / "pressure-input-exact.tsv", selected)
        write_requests(directory / "matched-control.tsv", controls)
    return len(selected)


def select_warm(raw, streams, destination):
    seen = {request_key(row) for stream in streams for row in records(stream)}
    selected = []
    for row in records(raw):
        key = request_key(row)
        if key not in seen:
            selected.append(row)
            seen.add(key)
        if len(selected) == WARM:
            break
    if len(selected) != WARM:
        raise ValueError("independent warm-up has insufficient support")
    write_requests(destination, selected)


def assess(profile, file, directory, graph, receipt, execute):
    timing = directory / f"{profile}.tsv"
    profile_evidence = {"status": "failed", "stage": "benchmark"}
    summary = None
    try:
        samples = measure_input(file, graph, 1, profile)
        final = samples[-1]
        if final["queries"] != final["distinct"]:
            raise ValueError("benchmark input has duplicate requests")
        evidence = dict(
            queries=final["queries"], flips=final["flip"],
            original_no=final["original_no"], stretch=final["stretch"],
            fault_keys=final["fault_keys"], request_sha256=final["requests_sha256"],
            answer_sha256=final["answers_sha256"], input_sha256=digest(file),
        )
        write_rows(directory / f"{profile}-input.tsv", samples)
        profile_evidence.update(evidence)
        execute("benchmark", profile, file, timing)
        check_timings(timing, [s["queries"] for s in samples], ROUNDS, INDEXED, True)
        time_rows = records(timing)
        for row in time_rows:
            if int(row["peak_kib"]) > MEMORY_KIB:
                raise ValueError("observed RSS exceeds the address-space limit")
            if row["phase"] == "warm-replay" and int(row["warmup"]) != WARM:
                raise ValueError("warm-up sample size mismatch")
        profile_evidence.update(status="verified", timings_sha256=digest(timing), measurements=len(time_rows))
        summary = timing
    except (subprocess.CalledProcessError, TimeoutError, ValueError) as error:
        profile_evidence["reason"] = describe(error)
    write_evidence(directory / f"{profile}.json", profile_evidence)
    receipt["profiles"][profile] = profile_evidence
    print(graph, profile, profile_evidence["status"],
          profile_evidence.get("queries", "-"), profile_evidence.get("flips", "-"), flush=True)
    return summary


def describe(error):
    if isinstance(error, subprocess.CalledProcessError):
        if error.returncode in (124, 137):
            return f"resource-or-time-limit (exit {error.returncode}); see stage log"
        return f"benchmark-or-oracle-error (exit {error.returncode}); see stage log"
    return str(error).replace(str(ROOT), ".")


def graph_experiment(output, graph, sources, bench, generator, cpu):
    natural_target, seed = GRAPHS[graph]
    directory = output / graph / "group-1"
    directory.mkdir(parents=True)
    elapsed_from = time.monotonic()
    commands = []
    receipt = {"cpu": cpu, "source_count": sources, "profiles": {}, "commands": commands}

    def remaining():
        return int(GRAPH_BUDGET - (time.monotonic() - elapsed_from))

    stage = "freeze"
    completed = []
    try:
        args, proof = freeze_graph(graph, directory, sources, seed)
        receipt.update(proof)
        natural_seed, stress_seed = seed + 97_205, seed + 191_219
        receipt.update(natural_seed=natural_seed, stress_seed=stress_seed)

        def launch(name, command, seconds):
            bounded = min(seconds, remaining())
            log = directory / f"{name}.log"
            commands.append(dict(stage=name, timeout_seconds=bounded, log=str(log.relative_to(output)),
                                 args=list(map(repo_argument, command))))
            return run_limit(cpu, command, bounded, log)

        stage = "natural-oracle"
        natural_root = directory / "natural-flow"
        per_source = (natural_target + sources - 1) // sources + 8
        launch(stage, [generator, *args, str(CAP), str(natural_seed), natural_root,
                       "generate", str(per_source)], 420)
        natural = natural_root / "natural-unique.tsv"
        freeze_unique(natural_root / "natural.tsv", natural, natural_target)
        stage = "pressure-oracle"
        raw = directory / "stress-flow"
        launch(stage, [generator, *args, str(CAP), str(stress_seed), raw, "generate", "80"], 420)
        support = freeze_pressure(raw, directory)
        warm = directory / "warm.tsv"
        inputs = {"natural": natural}
        if support:
            inputs["flip-50"] = directory / "pressure-input-exact.tsv"
            receipt["matched_control_sha256"] = digest(directory / "matched-control.tsv")
        else:
            receipt["profiles"]["flip-50"] = {"status": "unsupported-no-matched-queries"}
        select_warm(raw / "natural.tsv", inputs.values(), warm)
        receipt["warm_sha256"] = digest(warm)
        write_evidence(directory / "receipt.json", receipt)

        def execute(_, name, input_file, timing):
            launch(f"timing-{name}", [bench, *args, input_file, warm, timing,
                                     str(ROUNDS), "indexed"], 600)

        stage = "benchmark"
        for name, file in inputs.items():
            timing = assess(name, file, directory, graph, receipt, execute)
            if timing is not None:
                completed.append(timing)
    except (subprocess.CalledProcessError, TimeoutError, ValueError) as error:
        receipt["failed_stage"] = stage
        receipt["reason"] = describe(error)
        print(graph, stage, "failed", receipt["reason"], flush=True)

    for name in ("natural", "flip-50"):
        receipt["profiles"].setdefault(name, {
            "status": "unmeasured",
            "reason": receipt.get("reason", "profile did not run"),
        })
    receipt["elapsed_seconds"] = round(time.monotonic() - elapsed_from, 3)
    write_evidence(directory / "receipt.json", receipt)
    return completed, directory / "receipt.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("cache/failure-reachability/showcase/cross"))
    parser.add_argument("--graphs", choices=GRAPHS, nargs="+", default=list(GRAPHS))
    parser.add_argument("--live-roots", choices=(1, 4), type=int, default=1)
    parser.add_argument("--cpus", nargs="+", type=int,
                        help="one Linux CPU ID per selected graph, on distinct physical cores")
    args = parser.parse_args()

    requested = list(dict.fromkeys(args.graphs))
    available = sorted(os.sched_getaffinity(0))
    topology = {
        cpu: Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list").read_text().strip()
        for cpu in available
    }
    representative_cpu = {}
    for cpu, core in topology.items():
        representative_cpu.setdefault(core, cpu)
    cpus = args.cpus if args.cpus is not None else list(representative_cpu.values())[:len(requested)]
    if len(cpus) != len(requested) or any(cpu not in topology for cpu in cpus):
        parser.error("provide one available CPU per selected graph")
    physical = {topology[cpu] for cpu in cpus}
    if len(physical) != len(cpus):
        parser.error("selected CPUs must be on distinct physical cores")
    graph_cpus = dict(zip(requested, cpus))

    output = ROOT / args.out
    output.mkdir(parents=True)
    bench, generator, protocol = compile_run(output)
    script = Path(__file__)
    versioned = run(["git", "show", "HEAD:" + str(script.relative_to(ROOT))],
                    stdout=subprocess.PIPE, text=False).stdout
    archive = output / "source" / script.relative_to(ROOT)
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(versioned)
    if digest(archive) != digest(script):
        raise ValueError("launch a checkout containing the frozen benchmark driver")
    protocol.update(launcher_sha256=digest(archive), source_count={g: args.live_roots
        if g == "soc-LiveJournal1" else 4 for g in requested}, warmup_queries=WARM,
        graphs=requested, cpus=graph_cpus, method_suite="indexed", repeats=ROUNDS,
        hot_phase="full workload replay after cold run and a disjoint 64-request warm-up",
        graph_budget_seconds=GRAPH_BUDGET, profile_timeout_seconds=600, workload_timeout_seconds=420)
    write_evidence(output / "protocol.json", protocol)

    complete, receipts = [], []
    with ThreadPoolExecutor(max_workers=len(requested)) as executor:
        jobs = [executor.submit(graph_experiment, output, g, protocol["source_count"][g],
                                bench, generator, graph_cpus[g])
                for g in requested]
        for job in as_completed(jobs):
            timings, receipt = job.result()
            complete.extend(timings)
            receipts.append(receipt)

    summarize(complete, output)
    statuses = []
    for path in sorted(receipts):
        receipt = json.loads(path.read_text())
        for name, detail in receipt["profiles"].items():
            statuses.append(dict(graph=path.parent.parent.name, profile=name,
                                 sources=receipt["source_count"], status=detail["status"],
                                 queries=detail.get("queries", 0), flips=detail.get("flips", 0),
                                 reason=detail.get("reason", ""), receipt_sha256=digest(path)))
    write_rows(output / "coverage.tsv", statuses)
    artifacts = [item for item in output.glob("*.tsv")]
    write_evidence(output / "verification.json", {
        "expected_cells": len(requested) * 2,
        "verified_cells": len(complete),
        "physical_cores": len(physical),
        "sha256": {p.name: digest(p) for p in artifacts},
    })
    print(f"Verified {len(complete)}/{len(requested)*2} indexed comparison cells", flush=True)


if __name__ == "__main__":
    main()
