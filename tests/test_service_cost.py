"""Guard direction, rounding and tied methods in integer service-volume intervals."""
import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/radius"))
from benchmark_summary import lower_envelope, combine_holdouts, service_choices


class ServiceCostTest(unittest.TestCase):
    def test_integer_intersection_and_identical_lines(self):
        lines = {"search": (0, Fraction(2)), "table": (3, Fraction(1)),
                 "same": (3, Fraction(1)), "dominated": (5, Fraction(4))}
        self.assertEqual(lower_envelope(lines), [
            [1, 2, "search"], [3, 3, "same,search,table"], [4, "", "same,table"]])

    def test_fractional_crossing(self):
        self.assertEqual(lower_envelope({"search": (0, Fraction(2)), "table": (3, Fraction(0))}),
                         [[1, 1, "search"], [2, "", "table"]])

    def test_win_counts_include_both_methods_at_a_tie(self):
        group = dict(session="main", graph="g", budget_bpv="4", space_scope="native")
        rows = [dict(**group, pair=i, q_first=start, q_last=end, lowest_cost_methods=wins)
                for i, start, end, wins in ((1, 1, 3, "base"), (1, 4, "", "table"),
                                            (2, 1, 4, "base"), (2, 5, 5, "base,table"), (2, 6, "", "table"))]
        counts = {(r["q_first"], r["method"]): r["lowest_cost_observations"] for r in service_choices(rows)}
        self.assertEqual(counts, {(1, "base"): 2, (4, "base"): 1, (4, "table"): 1,
                                  (5, "base"): 1, (5, "table"): 2, (6, "table"): 2})

    def test_new_sources_are_weighted_and_build_charged_once(self):
        common = dict(session="main", graph="g", method="m", pair="1", budget_bpv="4",
                      graph_sha256="g", config_sha256="f", table_sha256="t", index_bytes="6", build_s="2")
        parts = [dict(common, split=str(i), query_sha256=str(i), queries=str(q), batch_ns=str(ns))
                 for i, (q, ns) in enumerate([(1, 100), (2, 400), (7, 700)])]
        row, = combine_holdouts(parts)
        self.assertAlmostEqual(row["mean_us"], .12)
        self.assertAlmostEqual(row["cost_1m_s"], 2.12)
        parts[0]["table_sha256"] = "different"
        with self.assertRaises(ValueError):
            combine_holdouts(parts)
