"""Validate archived short-stream aggregates and reject corrupt paired designs."""

import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/failure_reachability"))
from compact_eval import summarize, validate_complete
from lifetime import GRAPHS, OUTPUT, PROFILES, REQUESTS, read_rows


def check_replay():
    data = OUTPUT / "short-replay"
    expected = {(g, p) for g in ("email-Eu-core", "web-Google", "web-BerkStan", "cit-Patents")
                for p in PROFILES}
    truth = {(row["graph"], row["profile"]): row for row in read_rows(OUTPUT / "short-truth.tsv")}
    binary = set()
    for graph, profile in expected:
        path = data / graph / profile
        ref = truth[graph, profile]
        protocol = json.loads((path / "protocol.json").read_text())
        assert protocol["graph"] == graph and protocol["profiles"] == [profile]
        assert protocol["roots"] == list(map(int, ref["roots"].split(",")))
        assert protocol["threads"] == 1 and protocol["memory_cap_bytes"] == 48 * 1024**3
        assert all(protocol[key] == ref[key] for key in ("graph_sha256", "workload_sha256"))
        binary.add(protocol["binary_sha256"])
        row, = read_rows(path / "workloads.tsv")
        assert int(row["forward_checked"]) == REQUESTS
        assert all(row[k] == ref[k] for k in row if k.endswith("_sha256"))
    assert len(binary) == 1 and all(binary)
    with tempfile.TemporaryDirectory() as work:
        dest = Path(work)
        summarize({}, data, dest)
        rows = read_rows(dest / "coverage.tsv")
        assert {(r["graph"], r["profile"]) for r in rows if r["status"] == "verified"} == expected
        for name in ("coverage.tsv", "summary.tsv", "pareto.tsv"):
            assert (data / name).read_bytes() == (dest / name).read_bytes(), name
    print("twelve replay cells share one binary, frozen inputs and matching aggregate tables")


def check():
    with tempfile.TemporaryDirectory() as work:
        data = Path(work)
        for graph in GRAPHS:
            for profile in PROFILES:
                shutil.copytree(OUTPUT / graph / profile, data / graph / profile)
        shutil.copyfile(OUTPUT / "coverage.tsv", data / "coverage.tsv")
        summarize(validate_complete(data), data, data)
        for name in ("coverage.tsv", "summary.tsv", "pareto.tsv"):
            assert (data / name).read_bytes() == (OUTPUT / name).read_bytes(), name

        def reject(path, changed):
            saved = path.read_text()
            path.write_text(changed)
            try:
                summarize(validate_complete(data), data, data)
            except ValueError:
                return
            finally:
                path.write_text(saved)
            raise AssertionError(f"accepted damaged {path.name}")

        ledger = data / "coverage.tsv"
        lines = ledger.read_text().splitlines(keepends=True)
        reject(ledger, "".join(lines[:-1]))
        reject(ledger, "".join(lines[:-1] + [lines[1]]))
        cell = data / GRAPHS[0] / PROFILES[0]
        for name in ("cold-repeats.tsv", "hot-repeats.tsv"):
            rows = cell / name
            lines = rows.read_text().splitlines(keepends=True)
            reject(rows, "".join(lines[:-1] + [lines[-2]]))
        protocol = cell / "protocol.json"
        info = json.loads(protocol.read_text())
        info["roots"].reverse()
        reject(protocol, json.dumps(info))
        workload = cell / "workloads.tsv"
        for i in (-3, -1):
            records = workload.read_text()
            reject(workload, records.replace(records.strip().split("\t")[i], "0" * 64))
        print("three archived tables match, seven corrupt designs rejected")


if __name__ == "__main__":
    check()
    check_replay()
