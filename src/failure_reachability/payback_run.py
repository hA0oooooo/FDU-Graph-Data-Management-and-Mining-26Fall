"""Run same-source repeated streams. All time checkpoints are measured, not extrapolated."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import subprocess

from adaptive_run import fresh_flows
from construct_inputs import BASE, HERE, digest
from construct_run import FLAGS

ARCHIVE = BASE / "payback"
WORK = Path("cache/failure-reachability/payback")
INPUTS = BASE / "adaptive/inputs.json"
SUPPORT = BASE / "adaptive/support.tsv"
METHODS = ("direct", "inplace", "push", "fix4-1", "cached")
PROFILES = ("sample", "paired", "shared", "drift")
PASSES = (1, 2, 4, 8, 16, 32, 64, 128)
HEADER = "graph source profile n round position method passes build_ns query_ns bytes peak_kib misses"


def offset(source, profile):
    return (source + PROFILES.index(profile)) % len(METHODS)


def run(cpus):
    topology = Path("/sys/devices/system/cpu")
    cores = {(topology / f"cpu{i}/topology/thread_siblings_list").read_text() for i in cpus}
    assert 0 < len(cpus) == len(cores) <= 24 and set(cpus) <= os.sched_getaffinity(0)
    WORK.mkdir(parents=True, exist_ok=True)
    graph_data, jobs = fresh_flows()
    for g, item in graph_data.items():
        assert digest(f"dataset/prepared/{g}.edges") == item["sha256"]
    src, exe = HERE / "payback.cpp", WORK / "bench"
    subprocess.run(["g++", *FLAGS, src, "-o", exe], check=True)
    deps = subprocess.check_output(["g++", *FLAGS, "-MM", src], text=True).replace("\\\n", " ").split()[1:]
    deps += [HERE / f for f in ("payback_run.py", "adaptive_run.py", "construct_inputs.py",
                                "review_eval.py", "construct_run.py")]
    code = {str(Path(p).resolve().relative_to(Path.cwd())): digest(p) for p in deps}
    meta = dict(code=code, binary=digest(exe), flags=FLAGS, workers=len(cpus), limit_gib=8,
                compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip(),
                inputs=digest(INPUTS), support=digest(SUPPORT), threads=1, rounds=5,
                passes=PASSES, methods=METHODS, slots=2048)
    # Split heavy graphs across lanes; each stream stays on one core for every comparison.
    lanes = [{} for _ in cpus]
    order = ["soc-LiveJournal1", "soc-Pokec", "wiki-Talk", "cit-Patents",
             "web-BerkStan", "web-Google", "email-Eu-core"]
    for i, (g, s, _, root, profiles) in enumerate(sorted(jobs, key=lambda x: order.index(x[0]))):
        for j, profile in enumerate(reversed(profiles)):
            lane = lanes[(i + j * 7) % len(cpus)]
            line = f"{s} {profile} {root / (profile + '.tsv')} {offset(s, profile)}\n"
            lane.setdefault(g, []).append(line)

    def worker(job):
        cpu, lane = job
        records = []
        for g, lines in lane.items():
            cmd = ["taskset", "-c", str(cpu), "prlimit", "--as=8589934592", "--", exe,
                   str(graph_data[g]["nodes"]), f"dataset/prepared/{g}.edges"]
            out = subprocess.check_output(cmd, text=True, input="".join(lines)).splitlines()
            assert len(out) == 5 * len(METHODS) * len(PASSES) * len(lines)
            records.extend(f"{g}\t{row}\n" for row in out)
        return "".join(records)

    with ThreadPoolExecutor(len(cpus)) as pool:
        raw = HEADER.replace(" ", "\t") + "\n" + "".join(pool.map(worker, zip(cpus, lanes)))
    path = WORK / "rounds.tsv.gz"
    path.write_bytes(gzip.compress(raw.encode(), mtime=0))
    meta["raw"] = digest(path)
    (WORK / "protocol.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(len(raw.splitlines()) - 1, "measurements")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cores", nargs="+", type=int)
    run(parser.parse_args().cores)
