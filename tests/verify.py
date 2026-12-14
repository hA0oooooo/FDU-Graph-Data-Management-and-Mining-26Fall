"""Recompute the archived results without rebuilding graphs or running benchmarks."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/failure_reachability"


def check(script, *args):
    subprocess.run([sys.executable, "-E", "-B", script, *args], cwd=ROOT,
                   stdout=subprocess.DEVNULL, check=True)


if __name__ == "__main__":
    for study in (
        "threshold_summary", "construct_summary", "construct_holdout", "joint_summary",
        "fault_coverage", "payback_summary", "native_archive", "arrival_replay",
        "arrival_prefix", "reuse_scope", "reuse_origins", "adaptive_prefix",
        "adaptive_summary", "adaptive_depth", "layer_study", "layer_diagnosis",
        "layer_tail", "bounded_build", "conditional_build", "local_factorial", "horizon_study",
    ):
        check(SRC / f"{study}.py", "verify")
    check(SRC / "repair_ablation.py", "--verify")
    check(SRC / "sparse_batch.py", "--audit")
    check(SRC / "selection_verify.py")
    with TemporaryDirectory() as tmp:
        check(SRC / "inline_eval.py", "audit", "--out", tmp)
    # Recompute the full seven-graph tables and the four-graph replay in isolation.
    check(ROOT / "tests/failure_short.py")
    print("Archived results verified")
