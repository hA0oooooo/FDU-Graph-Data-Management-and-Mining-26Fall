"""Recompute paired cost curves and sustained leads from frozen payback trials."""
import argparse
from collections import defaultdict
import csv
import gzip
import json
from pathlib import Path
from statistics import geometric_mean, median

from joint_summary import fmt, table
from payback_run import (ARCHIVE, FLAGS, HEADER, INPUTS, METHODS, PASSES, PROFILES, SUPPORT,
                         WORK, digest, offset)


def checked_trials(folder):
    meta = json.loads((folder / "protocol.json").read_text())
    assert meta["inputs"] == digest(INPUTS) and meta["support"] == digest(SUPPORT)
    assert meta["raw"] == digest(folder / "rounds.tsv.gz")
    assert meta["methods"] == list(METHODS) and meta["passes"] == list(PASSES)
    assert meta["rounds"] == 5 and meta["threads"] == 1 and 0 < meta["workers"] <= 24
    assert meta["slots"] == 2048 and meta["limit_gib"] == 8 and meta["flags"] == FLAGS
    for file, sha in meta["code"].items():
        assert digest(file) == sha, file
    if folder == WORK:
        assert digest(WORK / "bench") == meta["binary"]
    else:
        assert digest(__file__) == meta["analysis"]
    graph = json.loads(INPUTS.read_text())["graphs"]
    sizes = {(g, a["source"], p): a["flows"][p]["rows"]
             for g, x in graph.items() for a in x["selected"] for p in PROFILES}
    with SUPPORT.open() as f:
        unique = {(r["graph"], int(r["source"]), r["profile"]): int(r["unique"])
                  for r in csv.DictReader(f, delimiter="\t") if r["profile"] in PROFILES}
    assert len(sizes) == 224 and sizes.keys() == unique.keys()
    groups = {k: {} for k, n in sizes.items() if n}
    assert len(groups) == 218
    with gzip.open(folder / "rounds.tsv.gz", "rt") as f:
        assert f.readline().strip().split() == HEADER.split()
        for g, s, profile, n, r, pos, m, p, b, q, size, peak, misses in csv.reader(f, delimiter="\t"):
            key = (g, int(s), profile)
            r, p, b, q = map(int, (r, p, b, q))
            assert 0 <= r < 5 and 0 <= int(pos) < 5 and p in PASSES
            assert m == METHODS[(offset(int(s), profile) + r + int(pos)) % 5]
            assert int(n) == sizes[key] and min(b, q, int(size), int(peak)) > 0
            assert int(peak) < 8 * 1024**2 and 0 < unique[key] <= 2048
            assert int(misses) == (unique[key] if m == "cached" else 0)
            assert (m, r, p) not in groups[key]
            groups[key][m, r, p] = b, q, int(size), int(peak)
    for key, trials in groups.items():
        assert len(trials) == 5 * len(METHODS) * len(PASSES), key
        for m in METHODS:
            for r in range(5):
                series = [trials[m, r, p] for p in PASSES]
                assert len({a[0] for a in series}) == 1
                assert all(a[1] < b[1] for a, b in zip(series, series[1:]))
        assert len({a[2] for (m, _, _), a in trials.items() if m in METHODS[:3]}) == 1
    return meta, groups, sizes


def sustained(wins):
    # The first qualifying checkpoint must also have a later confirmation.
    return next((p for i, p in enumerate(PASSES[:-1]) if min(wins[i:]) >= 4), None)


def reports(groups, sizes):
    details, summary = [], []
    by_graph = defaultdict(list)
    for (g, s, profile), trials in sorted(groups.items()):
        n = sizes[g, s, profile]
        for ref in METHODS:
            if ref == "inplace":
                continue
            wins, ratios = [], []
            for p in PASSES:
                def total(m, r):
                    b, q, _, _ = trials[m, r, p]
                    return b + q
                paired = [total(ref, r) / total("inplace", r) for r in range(5)]
                wins.append(sum(x > 1 for x in paired))
                ratios.append(median(paired))
            first = sustained(wins)
            details.append(dict(graph=g, source=s, profile=profile, n=n, reference=ref,
                                confirmed_pass=first or "", confirmed_queries=n*first if first else "",
                                **{f"ratio_{p}": fmt(x) for p, x in zip(PASSES, ratios)},
                                **{f"wins_{p}": x for p, x in zip(PASSES, wins)}))
            by_graph[profile, ref, g].append((ratios, wins, first, n))
    for profile in PROFILES:
        for ref in METHODS:
            if ref == "inplace":
                continue
            graphs = {g: rows for (p, m, g), rows in by_graph.items() if p == profile and m == ref}
            for name, panel in [("all", graphs), *[(g, {g: rows}) for g, rows in graphs.items()]]:
                flat = [item for rows in panel.values() for item in rows]
                passed = [p*n for _, _, p, n in flat if p]
                def ratio(i):
                    return fmt(geometric_mean(geometric_mean(a[i] for a, _, _, _ in rows)
                                              for rows in panel.values()))
                summary.append(dict(profile=profile, reference=ref, graph=name, sources=len(flat),
                                    first_wins=sum(a[0] > 1 for a, _, _, _ in flat),
                                    last_wins=sum(a[-1] > 1 for a, _, _, _ in flat),
                                    last_stable=sum(w[-1] >= 4 for _, w, _, _ in flat),
                                    confirmed=len(passed),
                                    median_queries_if_confirmed=median(passed) if passed else "",
                                    **{f"ratio_{p}": ratio(i) for i, p in enumerate(PASSES)}))
    return {"sources.tsv": table(details), "summary.tsv": table(summary)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["collect", "verify"])
    parser.add_argument("--folder", type=Path, default=ARCHIVE)
    args = parser.parse_args()
    collect = args.action == "collect"
    meta, groups, sizes = checked_trials(WORK if collect else args.folder)
    files = reports(groups, sizes)
    if collect:
        args.folder.mkdir(parents=True, exist_ok=False)
        meta["analysis"] = digest(__file__)
        (args.folder / "protocol.json").write_text(json.dumps(meta, indent=2) + "\n")
        (args.folder / "rounds.tsv.gz").write_bytes((WORK / "rounds.tsv.gz").read_bytes())
        for name, text in files.items():
            (args.folder / name).write_text(text)
    for name, text in files.items():
        assert (args.folder / name).read_text() == text, name
    print(len(groups), "streams,", sum(sizes.values()) * 5 * 5 * PASSES[-1], "answers checked")
    for line in files["summary.tsv"].splitlines():
        if "\tall\t" in line:
            print(line)
