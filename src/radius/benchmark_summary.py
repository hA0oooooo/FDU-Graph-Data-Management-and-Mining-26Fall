"""Summarize paired radius measurements and the service volumes each index can serve economically."""
import argparse
import csv
import itertools
import statistics
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "output/adaptive-radius/benchmark"
VOLUMES = (100_000, 1_000_000, 10_000_000, 1_000_000_000)
PAIRS = (
    ("bibfs", "adaptive-demand"), ("uniform-global", "adaptive-demand"),
    ("uniform-global-3", "adaptive-demand-3"), ("adaptive-demand", "adaptive-demand-3"),
    ("uniform-global", "uniform-global-3"), ("kreach", "adaptive-demand"),
    ("vcrea-plus", "adaptive-demand"),
)


def read(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def write(path, rows):
    rows = iter(rows)
    first = next(rows)
    tmp = path.with_suffix(".part")
    with tmp.open("w") as stream:
        writer = csv.DictWriter(stream, first, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(itertools.chain([first], rows))
    tmp.replace(path)


def group(rows, *fields):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[f] for f in fields)].append(row)
    return result


def unique_methods(rows):
    by_method = {r["method"]: r for r in rows}
    if len(rows) != len(by_method):
        raise ValueError("duplicate method in a paired measurement")
    if any(len({r[f] for r in rows}) != 1 for f in ("graph_sha256", "query_sha256", "queries")):
        raise ValueError("method inputs differ within a pair")
    return by_method


def line(row):
    # Rational costs keep exact integer-service ties when two costs cross.
    return Fraction(row["build_s"]), Fraction(row["mean_us"]) / 1_000_000


def crossing(a, b):
    ba, ta = a
    bb, tb = b
    return (bb - ba) / (ta - tb) if ta != tb else None


def lower_envelope(lines):
    """Inclusive integer intervals for positive request counts; an empty end means infinity."""
    starts = {1}
    for a, b in itertools.combinations(lines.values(), 2):
        q = crossing(a, b)
        if q is not None and q >= 1:
            starts.update((int(q), int(q) + 1))
    ordered = sorted(starts)
    intervals = []
    for i, q in enumerate(ordered):
        costs = {m: b + q * t for m, (b, t) in lines.items()}
        best = min(costs.values())
        winners = ",".join(sorted(m for m, c in costs.items() if c == best))
        end = ordered[i + 1] - 1 if i + 1 < len(ordered) else ""
        if intervals and intervals[-1][2] == winners:
            intervals[-1][1] = end
        else:
            intervals.append([q, end, winners])
    return intervals


def projected_costs(rows, sizes):
    cross, intervals = [], []
    for (session, graph, budget, pair), cell in group(rows, "session", "graph", "budget_bpv", "pair").items():
        measures = unique_methods(cell)
        # Capped-candidate arms and full-probe builders are diagnostics, not deployment choices.
        primary = {m: r for m, r in measures.items()
                   if m not in ("uniform-global-3", "adaptive-demand-3", "adaptive-full", "adaptive-global")}
        meta = dict(session=session, graph=graph, budget_bpv=budget, pair=pair)
        lines = {m: line(r) for m, r in sorted(primary.items())}
        for (m, a), (n, b) in itertools.combinations(lines.items(), 2):
            q = crossing(a, b)
            changes = q is not None and q > 0
            initial = m if a < b else n if b < a else "tie"
            eventual = m if a[::-1] < b[::-1] else n if b[::-1] < a[::-1] else "tie"
            cross.append(dict(**meta, method_a=m, method_b=n, lower_near_zero=initial,
                              lower_at_large_q=eventual, positive_crossing_queries=float(q) if changes else "",
                              first_integer_strictly_after=int(q) + 1 if changes else "",
                              identical=int(a == b)))
        for scope in ("native", "within_cap"):
            eligible = {m: v for m, v in lines.items() if scope == "native" or
                        Fraction(primary[m]["index_bytes"]) <= int(budget) * sizes[graph]}
            if not eligible:
                raise ValueError("no feasible method, including online search")
            for lo, hi, winners in lower_envelope(eligible):
                intervals.append(dict(**meta, space_scope=scope, q_first=lo, q_last=hi,
                                      lowest_cost_methods=winners))
    return cross, intervals


def cross_summary(rows):
    fields = ("session", "graph", "budget_bpv", "method_a", "method_b")
    for key, cell in group(rows, *fields).items():
        values = [r["positive_crossing_queries"] for r in cell if r["positive_crossing_queries"] != ""]
        yield dict(**dict(zip(fields, key)), observations=len(cell), positive_crossings=len(values),
                   min_queries=min(values, default=None), median_queries=statistics.median(values) if values else None,
                   max_queries=max(values, default=None))


def service_choices(intervals):
    """Count how many deployments prefer each method throughout each integer interval."""
    fields = ("session", "graph", "budget_bpv", "space_scope")
    for key, cell in group(intervals, *fields).items():
        changes = defaultdict(Counter)
        for row in cell:
            for method in row["lowest_cost_methods"].split(","):
                changes[row["q_first"]][method] += 1
                if row["q_last"] != "":
                    changes[row["q_last"] + 1][method] -= 1
        counts = Counter()
        starts = sorted(changes)
        pairs = len({r["pair"] for r in cell})
        for i, start in enumerate(starts):
            counts.update(changes[start])
            end = starts[i + 1] - 1 if i + 1 < len(starts) else ""
            for method, wins in sorted(counts.items()):
                if wins:
                    yield dict(**dict(zip(fields, key)), q_first=start, q_last=end,
                               method=method, lowest_cost_observations=wins, observations=pairs)


def paired(rows):
    stats = []
    for (session, graph, budget, split), cell in group(rows, "session", "graph", "budget_bpv", "split").items():
        blocks = [unique_methods(v) for v in group(cell, "pair").values()]
        if len(blocks) != 5:
            raise ValueError(f"expected five paired deployments: {session}, {graph}, {budget}, {split}")
        for ref, method in PAIRS:
            if not any(ref in block and method in block for block in blocks):
                continue
            for metric in ("build_s", "mean_us", *(f"cost_{q}_s" for q in VOLUMES)):
                savings, deltas = [], []
                for block in blocks:
                    def value(row):
                        if metric.startswith("cost_"):
                            count = int(metric.split("_")[1])
                            return float(row["build_s"]) + count * float(row["mean_us"]) / 1e6
                        return float(row[metric])
                    a, b = value(block[ref]), value(block[method])
                    deltas.append(a - b)
                    if a > 0:
                        savings.append(1 - b / a)
                med = statistics.median(savings) if savings else None
                better = sum(s > 0 for s in savings)
                stats.append(dict(session=session, graph=graph, budget_bpv=budget, split=split,
                                  reference=ref, candidate=method, metric=metric, pairs=len(blocks),
                                  median_absolute_saving=statistics.median(deltas),
                                  valid_ratios=len(savings), median_relative_saving=med,
                                  min_relative_saving=min(savings, default=None),
                                  max_relative_saving=max(savings, default=None), favorable=better,
                                  passes_threshold=len(savings) == 5 and med >= .05 and better >= 4))
    return stats


def combine_holdouts(rows):
    merged = []
    for _, parts in group(rows, "session", "graph", "budget_bpv", "method", "pair").items():
        if len(parts) != 3 or len({r["split"] for r in parts}) != 3:
            raise ValueError("expected three different held-out source batches")
        if any(len({r[k] for r in parts}) != 1 for k in ("config_sha256", "table_sha256", "build_s")):
            raise ValueError("configuration or construction cost changed between held-out batches")
        first = parts[0]
        count = sum(int(r["queries"]) for r in parts)
        nanos = sum(int(r["batch_ns"]) for r in parts)
        hashes = ",".join(r["query_sha256"] for r in sorted(parts, key=lambda r: r["split"]))
        merged.append(dict(session=first["session"], graph=first["graph"], budget_bpv=first["budget_bpv"],
                           method=first["method"], pair=first["pair"], split="holdouts-combined",
                           graph_sha256=first["graph_sha256"], query_sha256=hashes, queries=count,
                           batch_ns=nanos, mean_us=nanos / (1000 * count), build_s=first["build_s"],
                           index_bytes=first["index_bytes"], cost_1m_s=float(first["build_s"]) + nanos / (1000 * count)))
    return merged


def group_effects(rows):
    fields = ("session", "graph", "budget_bpv", "pair", "split", "k", "class")
    for key, parts in group(rows, *fields).items():
        by_method = {r["method"]: r for r in parts}
        base = by_method["bibfs"]
        for method, row in by_method.items():
            count = int(row["queries"])
            if count != int(base["queries"]):
                raise ValueError("different class counts in paired mechanism measurements")
            saved = int(base["scans"]) - int(row["scans"])
            def ratio(a, b):
                return a / b if b else None
            yield dict(**dict(zip(fields, key)), method=method, queries=count,
                       base_scans=base["scans"], method_scans=row["scans"], saved_scans=saved,
                       saved_scans_per_query=ratio(saved, count), relative_scan_saving=ratio(saved, int(base["scans"])),
                       certified_share_of_positives=ratio(int(row["certified_true"]), int(row["positives"])),
                       pruned_share_of_lookups=ratio(int(row["pruned"]), int(row["lookups"])))


def summarize(dest):
    main = read(dest / "main.tsv")
    transfer = read(dest / "transfer.tsv")
    from radius_benchmark import BUDGET_GRAPHS, BUDGETS, HOLDOUTS, METHODS, PAIRS as repeats, study_schedule
    expected_main = sum(len(methods) * repeats for _, _, _, methods in study_schedule())
    expected_transfer = len(BUDGET_GRAPHS) * len(BUDGETS) * len(HOLDOUTS) * len(METHODS) * repeats
    if len(main) != expected_main or len(transfer) != expected_transfer:
        raise ValueError("incomplete experiment: expected all paired deployments and held-out batches")
    history = DEFAULT.parent / "demand-profile"
    prior_main = [dict(r, session="original", budget_bpv="4", split="benchmark")
                  for r in read(history / "main.tsv") if r["load"] == "mixed"]
    # External historical ranks have one observation per method and no matched repetitions.
    external = [dict(r, session="historical-baselines", budget_bpv="4", pair="", split="benchmark",
                     index_bytes=r["index_allocated_bytes"])
                for r in read(history / "historical.tsv")]
    sizes = {r["graph"]: int(r["nodes"]) for r in read(ROOT / "dataset/graph_stats.tsv")}
    merged = combine_holdouts(transfer)
    cross, intervals = projected_costs(prior_main + external + main, sizes)
    write(dest / "crossovers.tsv", cross)
    write(dest / "service-intervals.tsv", intervals)
    write(dest / "crossover-summary.tsv", cross_summary(cross))
    write(dest / "service-choice.tsv", service_choices(intervals))
    write(dest / "budget-transfer.tsv", merged)
    write(dest / "comparison.tsv", paired(prior_main + main + transfer + merged))
    write(dest / "group-effects.tsv", group_effects(read(dest / "mechanism.tsv")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=DEFAULT)
    summarize(parser.parse_args().output)
