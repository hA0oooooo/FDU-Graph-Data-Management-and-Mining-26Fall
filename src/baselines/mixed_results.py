"""Export verified mixed-order K-Reach and ESTI measurements from local receipts."""
import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "output/baselines"


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    with tmp.open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=data[0], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)
    tmp.replace(path)


def checked(graph, answers, column, graph_sha, query_sha):
    folder = ROOT / "dataset/workloads" / graph
    spec = json.loads((folder / "benchmark.json").read_text())
    benchmark = folder / "benchmark.tsv"
    if (graph_sha != spec["graph_sha256"] or query_sha != spec["splits"]["benchmark"]["sha256"]
            or query_sha != digest(benchmark)):
        raise ValueError(f"{graph}: frozen input changed")
    truth = [str(int(0 <= int(q["d"]) <= int(q["k"]))) for q in rows(benchmark)]
    if [r[column] for r in rows(answers)] != truth or len(truth) != spec["splits"]["benchmark"]["queries"]:
        raise ValueError(f"{graph}: answer stream mismatch or incomplete")
    return len(truth)


def esti():
    data = []
    for graph in ("soc-LiveJournal1", "soc-Pokec"):
        folder = BASE / "esti/runs" / graph
        rec = json.loads((folder / "receipt.json").read_text())
        variant = "esti_expanded" if graph == "soc-LiveJournal1" else "esti"
        m = rec[variant]
        answers = folder / (variant + ".tsv")
        n = checked(graph, answers, "answer", rec["graph_sha256"], rec["test_sha256"])
        if (m["status"], m["mismatches"], m["query_repeats"], m["memory_gib"], m["queries"]) != ("passed", 0, 5, 48, n):
            raise ValueError(f"{graph}: invalid ESTI receipt")
        data.append(dict(graph=graph, method="esti", status="verified", variant=variant, queries=n, mismatches=0,
                         build_s=m["build_ms"]/1000, index_bytes=m["index_allocated_bytes"],
                         mean_us=m["median_batch_ms"]*1000/n, ready_kib=m["ready_rss_kib"],
                         peak_kib=m["process_peak_kib"], threads=1, memory_gib=48, warmup=1, timed_batches=5,
                         graph_sha256=rec["graph_sha256"], query_sha256=rec["test_sha256"], answers_sha256=digest(answers)))
    write(BASE / "esti/mixed.tsv", data)


def kreach():
    data = []
    for path in sorted((BASE / "kreach/runs").glob("*/receipt.json")):
        rec = json.loads(path.read_text())
        conf, m = rec["identity"], rec["metrics"]
        folder = path.parent
        if any(digest(folder / name) != sha for name, sha in rec["files"].items()):
            raise ValueError(f"{path}: component checksum differs")
        n = checked(m["graph"], folder/"answers.tsv", "yes", m["graph_sha256"], m["query_sha256"])
        if (rec["thresholds"], conf["repeats"], conf["warmup"], conf["threads"], conf["memory_bytes"],
                m["mismatches"], m["queries"]) != ([2, 4, 6], 5, 1, 1, 48*2**30, 0, n):
            raise ValueError(f"{path}: invalid K-Reach receipt")
        data.append(dict(graph=m["graph"], method="kreach", status="verified", queries=n, mismatches=0,
                         build_s=m["build_s"], index_bytes=m["index_bytes"], mean_us=m["mean_us"],
                         ready_kib=m["ready_kib"], peak_kib=m["peak_kib"], threads=1, memory_gib=48,
                         warmup=1, timed_batches=5, graph_sha256=m["graph_sha256"],
                         query_sha256=m["query_sha256"], answers_sha256=m["answers_sha256"]))
    if data:
        write(BASE / "kreach/mixed.tsv", data)


if __name__ == "__main__":
    esti()
    kreach()
