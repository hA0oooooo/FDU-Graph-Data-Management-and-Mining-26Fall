"""Paired total-cost intervals on continuous, first-pass prefixes."""
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from statistics import median

from arrival_replay import METHODS, compile_runner, path, replay_args, replay_jobs, run_job, stream_key, tasks
from native_archive import OUT, read
from review_eval import digest, records
from showcase_cross import write_evidence
from space_diagnostics import BASE, KEY, verify, write

WORK = BASE / "arrival-prefix"
SIZES = (100, 500, 1000, 2000, 5000, 10000, 20000, 50000)
ROUNDS = "arrival-prefix-rounds.tsv"
TABLE = "arrival-prefix.tsv"
MANIFEST = "arrival-prefix-manifest.json"


def run(args):
    exe = compile_runner(args, "arrival_prefix.cpp", "prefix", digest(OUT / "native-manifest.json"),
                         rounds=5, prefixes=SIZES)
    jobs = list(replay_jobs(args, exe))

    def worker(i):
        for dest, cmd in jobs[i::len(args.cpus)]:
            run_job(args.cpus[i], dest, cmd)

    with ThreadPoolExecutor(len(args.cpus)) as pool:
        list(pool.map(worker, range(len(args.cpus))))


def summarize(rows):
    lengths = {stream_key(r): int(r["queries"]) for r in records(OUT / "native-first-arrival.tsv")}
    if len(lengths) != 34 or set(lengths) != {stream_key(r) for r in tasks()}:
        raise ValueError("incomplete inputs")
    indexed = {}
    for row in rows:
        key = stream_key(row), row["method"], int(row["round"]), int(row["queries"])
        if key in indexed:
            raise ValueError(f"duplicate prefix {key}")
        indexed[key] = int(row["build_ns"]), int(row["query_ns"])
    intervals = []
    for key, limit in lengths.items():
        levels = [n for n in SIZES if n < limit] + [limit]
        costs = {m: {n: [] for n in [0] + levels} for m in METHODS}
        for method in METHODS:
            for i in range(5):
                previous, build = 0, None
                for n in levels:
                    b, q = indexed.pop((key, method, i, n))
                    if q <= previous or b <= 0 or (build is not None and build != b):
                        raise ValueError(f"inconsistent cumulative timing {key}/{method}/{i}")
                    costs[method][n].append(b+q)
                    previous, build = q, b
                costs[method][0].append(build)

        for left, right in combinations(METHODS, 2):
            # The build delta distinguishes a paid-back investment from an immediate lead.
            def delta(n):
                return [x-y for x, y in zip(costs[left][n], costs[right][n], strict=True)]
            build = median(delta(0))
            previous, last_confirmed = None, None
            for j, n in enumerate(levels):
                values = delta(n)
                gap = median(values)
                a, b = sum(v < 0 for v in values), sum(v > 0 for v in values)
                leader = left if a >= 4 and gap < 0 else right if b >= 4 and gap > 0 else "unresolved"
                if leader != previous:
                    block = dict(zip(KEY, key))
                    block.update(left=left, right=right, build_delta_ns=build, leader=leader,
                                 previous_n=levels[j-1] if j else 0, first_n=n, confirm_n="", last_n=n,
                                 left_wins=a, right_wins=b, first_delta_ns=gap, reversal=0)
                    intervals.append(block)
                elif leader != "unresolved" and not block["confirm_n"]:
                    block["confirm_n"] = n
                    block["reversal"] = int(last_confirmed is not None and last_confirmed != leader)
                    last_confirmed = leader
                block["last_n"] = n
                previous = leader
    if indexed:
        raise ValueError("unexpected streams, methods, rounds or prefixes")
    return intervals


def aggregate(work, out):
    protocol = read(work / "protocol.json")
    verify(work / "prefix", protocol["binary_sha256"])
    verify(OUT / "native-manifest.json", protocol["inputs_sha256"])
    raw = []
    for item in tasks():
        tags = {k: item[k] for k in KEY}
        fields = ("round", "method", "queries", "build_ns", "query_ns")
        for line in path(work, item).read_text().splitlines():
            raw.append({**tags, **dict(zip(fields, line.split("\t"), strict=True))})
    intervals = summarize(raw)
    out.mkdir(parents=True, exist_ok=True)
    write(out / ROUNDS, raw)
    write(out / TABLE, intervals)
    protocol["tables_sha256"] = {name: digest(out / name) for name in (ROUNDS, TABLE)}
    protocol["schedule"] = "Cyclic rotation. A fresh build per stream, method and round. One continuous pass including source lookup. All answers checked against the frozen stream after the final checkpoint."
    protocol["rule"] = "Paired total (build + cumulative query) differences, left minus right. Lead requires >=4 wins and strictly favorable median at two consecutive available checkpoints. Blocks retain unconfirmed leads and reversals."
    write_evidence(out / MANIFEST, protocol)


def audit(out):
    protocol = read(out / MANIFEST)
    verify(OUT / "native-manifest.json", protocol["inputs_sha256"])
    verify(OUT / "native-first-arrival.tsv", read(OUT / "native-manifest.json")["tables_sha256"]["native-first-arrival.tsv"])
    for name, sha in protocol["tables_sha256"].items():
        verify(out / name, sha)
    raw = records(out / ROUNDS)
    intervals = summarize(raw)
    if [{k: str(v) for k, v in row.items()} for row in intervals] != records(out / TABLE):
        raise ValueError("prefix interval mismatch")
    print(len(raw), "measurements,", len(raw)//25, "prefixes,", len(intervals), "intervals")
    for left, right in combinations(METHODS, 2):
        blocks = [r for r in intervals if r["left"] == left and r["right"] == right]
        last = {}
        for r in blocks:
            if r["confirm_n"]:
                last[stream_key(r)] = r["leader"]
        print(left, right, "last confirmed", sum(x == left for x in last.values()),
              sum(x == right for x in last.values()), "never confirmed", 34-len(last),
              "reversals", sum(r["reversal"] for r in blocks))


if __name__ == "__main__":
    args = replay_args(__doc__, WORK, OUT)
    if args.action == "run":
        run(args)
    if args.action != "verify":
        aggregate(args.work, args.out)
    audit(args.out)
