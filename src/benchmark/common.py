"""Shared native tools, frozen graph identities, and query partitions."""
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BUILD = ROOT / "cache/benchmark"
WORKLOADS = ROOT / "dataset/workloads"

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def compile_tool(name):
    source = HERE / (name + ".cpp")
    binary = BUILD / name
    headers = list(HERE.glob("*.hpp")) + [ROOT/"src/benchmark_metrics.hpp"]
    BUILD.mkdir(parents=True, exist_ok=True)
    if not binary.exists() or any(p.stat().st_mtime_ns > binary.stat().st_mtime_ns for p in [source, *headers]):
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            fresh = Path(tmp) / name
            subprocess.run(["g++", "-O3", "-std=c++17", str(source), "-o", str(fresh)], check=True)
            fresh.replace(binary)
    return binary


def read_rows(path):
    with path.open() as f:
        return list(csv.DictReader(f, delimiter="\t"))


def prior_sources(work):
    path = work / "prior-sources.txt"
    return {int(s) for s in path.read_text().splitlines()} if path.exists() else set()


def prepare(n, edges, work):
    used = prior_sources(work)
    work.mkdir(parents=True, exist_ok=True)
    binary = compile_tool("workloads")
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        excluded = Path(tmp) / "excluded.txt"
        excluded.write_text("".join(f"{v}\n" for v in sorted(used)))
        subprocess.run([binary, str(n), edges, excluded, work], check=True)
    manifest = dict(nodes=n, graph_sha256=digest(edges), seed=25112026, splits={})
    for split in ["train", "validation", "test"]:
        path = work / (split + ".tsv")
        rows = read_rows(path)
        sources = {int(q["s"]) for q in rows}
        if sources & used:
            raise ValueError("shared sources")
        used.update(sources)
        classes = {"within": 0, "beyond": 0, "unreachable": 0}
        for q in rows:
            d, k = int(q["d"]), int(q["k"])
            classes["unreachable" if d < 0 else "beyond" if d > k else "within"] += 1
        manifest["splits"][split] = dict(sha256=digest(path), queries=len(rows), sources=len(sources), **classes)
    (work / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def inputs(graph):
    work = ROOT/"dataset/workloads"/graph
    spec = json.loads((work/"manifest.json").read_text())
    bench = json.loads((work/"benchmark.json").read_text())
    edges = ROOT/"dataset/prepared"/(graph+".edges")
    hashes = {split: digest(work/(split+".tsv")) for split in ("train", "validation", "benchmark")}
    if (digest(edges) != spec["graph_sha256"] or bench["graph_sha256"] != spec["graph_sha256"] or
        any(hashes[s] != spec["splits"][s]["sha256"] for s in ("train","validation")) or
        hashes["benchmark"] != bench["splits"]["benchmark"]["sha256"]):
        raise ValueError(f"frozen inputs changed for {graph}")
    return work, edges, spec, hashes
