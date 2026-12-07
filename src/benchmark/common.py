"""Frozen graph and query inputs for the single-edge-failure benchmark."""

import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def inputs(graph):
    dataset = ROOT / "dataset"
    work = dataset / "workloads" / graph
    spec = json.loads((dataset / "frozen" / f"{graph}.json").read_text())
    bench = json.loads((work / "benchmark.json").read_text())
    edges = dataset / "prepared" / f"{graph}.edges"
    uniform = work / "benchmark-uniform.tsv"
    sha = digest(uniform)
    if (digest(edges) != spec["edges_sha256"] or bench["graph_sha256"] != spec["edges_sha256"]
            or bench["nodes"] != spec["nodes"] or sha != bench["groups"]["uniform"]["sha256"]):
        raise ValueError(f"frozen graph or source pool changed for {graph}")
    return uniform, edges, spec, sha
