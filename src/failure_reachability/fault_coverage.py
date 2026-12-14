"""Exhaustive fault check on email and a paired comparison on archived timings."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import gzip
import io
import json
from pathlib import Path
from statistics import geometric_mean, median
import subprocess
from tempfile import TemporaryDirectory

from joint_summary import ARCHIVE, bounds, digest, fmt, table, validate
from joint_run import FLAGS

TEST = Path("tests/failure_all_edges.cpp")
GRAPH = "email-Eu-core"
EDGES = Path("dataset/prepared/email-Eu-core.edges")
HEADER = "source\tk\tqueries\treachable\tflips\tdetour_yes\tdetour_no\n"


def compare(panel):
    with gzip.open(ARCHIVE / "rounds.tsv.gz", "rt") as f:
        groups = validate(panel, list(csv.DictReader(f, delimiter="\t")))
    result = []
    for h, width in [(2, 1), (4, 1), (6, 1), (6, 8)]:
        values = []
        for g, row in panel.items():
            ids = list(map(str, row["ids"]))
            ratios = []
            for key in (ids if width == 1 else [",".join(ids)]):
                data = groups[g, key, h]
                ratios.append(median(
                    min(data["fused"][r]["ns"], data["push"][r]["ns"]) /
                    data["inplace"][r]["ns"] for r in range(5)))
            values.append(ratios)
            result.append(dict(h=h, width=width, graph=g, ratio=fmt(geometric_mean(ratios)),
                               wins=sum(v > 1 for v in ratios), n=len(ratios), lower99="", upper99=""))
        lo, hi = map(fmt, bounds(values)) if (h, width) == (6, 1) else ("", "")
        result.append(dict(h=h, width=width, graph="all",
                           ratio=fmt(geometric_mean(map(geometric_mean, values))),
                           wins=sum(v > 1 for group in values for v in group),
                           n=sum(map(len, values)), lower99=lo, upper99=hi))
    return table(result)


def check_counts(text, ids):
    assert text.startswith(HEADER)
    rows = list(csv.reader(io.StringIO(text), delimiter="\t"))[1:]
    assert len(rows) == 7 * len(ids)
    queries = good = bad = flips = 0
    for i, row in enumerate(rows):
        s, k, count, reach, changed, yes, no = map(int, row)
        assert (s, k) == (ids[i // 7], i % 7) and count == 25571 * 1005
        assert 0 <= no <= changed <= reach <= count and 0 <= yes <= reach - changed
        assert reach % 25571 == 0
        if k == 0:
            assert reach == 25571 and changed == yes == no == 0
        else:
            # Every shortest-path loss at d <= k-1 is unresolved at threshold k.
            assert reach >= previous_reach and yes + no == previous_losses
        previous_reach, previous_losses = reach, changed + yes
        queries += count
        good += yes
        bad += no
        flips += changed
    print(f"queries={queries} flips={flips} detour_yes={good} detour_no={bad}")


def replay(graph):
    assert digest(EDGES) == graph["sha256"] and graph["nodes"] == 1005
    Path("cache").mkdir(exist_ok=True)
    with TemporaryDirectory(dir="cache") as tmp:
        binary = Path(tmp) / "check"
        subprocess.run(["g++", *FLAGS, TEST, "-o", binary], check=True)
        def check(s):
            return subprocess.check_output([binary, EDGES, str(s)], text=True)
        with ThreadPoolExecutor(4) as pool:
            return HEADER + "".join(pool.map(check, graph["ids"])), digest(binary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["run", "verify"])
    args = parser.parse_args()
    conf = json.loads((ARCHIVE / "protocol.json").read_text())
    assert digest(ARCHIVE / "sources.json") == conf["inputs"]
    assert digest(ARCHIVE / "rounds.tsv.gz") == conf["raw"]
    for path, sha in conf["sources"].items():
        assert digest(path) == sha, path
    panel = json.loads((ARCHIVE / "sources.json").read_text())
    graph = panel[GRAPH]
    report = compare(panel)
    identity = {"joint_protocol": digest(ARCHIVE / "protocol.json"), "graph": graph["sha256"],
                "test": digest(TEST), "runner": digest(__file__)}
    if args.mode == "run":
        coverage, binary = replay(graph)
        check_counts(coverage, graph["ids"])
        folder = Path("cache/failure-reachability/coverage")
        folder.mkdir(exist_ok=True, parents=True)
        (folder / "coverage.tsv").write_text(coverage)
        (folder / "repair-comparison.tsv").write_text(report)
        receipt = dict(identity, binary=binary, coverage=digest(folder / "coverage.tsv"),
                       compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip(),
                       comparison=digest(folder / "repair-comparison.tsv"), flags=FLAGS)
        (folder / "coverage.json").write_text(json.dumps(receipt, indent=2) + "\n")
    else:
        receipt = json.loads((ARCHIVE / "coverage.json").read_text())
        assert all(receipt[k] == v for k, v in identity.items())
        assert digest(ARCHIVE / "coverage.tsv") == receipt["coverage"]
        assert digest(ARCHIVE / "repair-comparison.tsv") == receipt["comparison"]
        assert (ARCHIVE / "repair-comparison.tsv").read_text() == report
        check_counts((ARCHIVE / "coverage.tsv").read_text(), graph["ids"])
    print("\n".join(line for line in report.splitlines() if "\tall\t" in line))
