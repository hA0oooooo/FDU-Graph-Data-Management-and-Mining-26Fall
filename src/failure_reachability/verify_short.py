"""Regenerate both frozen streams and check all answers by independent forward BFS."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import tempfile

from lifetime import (BATCHES, BATCH_SIZE, CACHE, COMPILER, GRAPHS, HERE, OUTPUT, PROFILES,
                      REQUESTS, ROOT, digest, input_identity, inputs, publish, read_rows)


def verify_cell(binary, data, graph, profile, frozen):
    identity, edges, nodes = frozen
    cell = data / graph / profile
    protocol = json.loads((cell / "protocol.json").read_text())
    if any(protocol.get(k) != v for k, v in identity.items()):
        raise ValueError(f"{cell}: source or graph mismatch")
    saved, = read_rows(cell / "workloads.tsv")
    with tempfile.TemporaryDirectory(dir=CACHE) as stage:
        path = Path(stage)
        roots = path / "roots"
        roots.write_text("".join(f"{s}\n" for s in identity["roots"]))
        subprocess.run([binary, str(nodes), edges, roots, path, profile, str(BATCHES), "0",
                        str(BATCH_SIZE)], check=True, env={**os.environ, "OMP_NUM_THREADS": "1"})
        result = dict(graph=graph, profile=profile, graph_sha256=identity["graph_sha256"],
                      workload_sha256=identity["workload_sha256"], roots=",".join(map(str, identity["roots"])))
        directory = path / profile
        for phase in ("cold", "warm"):
            for kind in ("requests", "answers"):
                key = f"{phase}_{kind}_sha256"
                result[key] = digest(directory / f"{phase}.{kind}")
                if result[key] != saved[key]:
                    raise ValueError(f"{cell}: {key} mismatch")
            n = (directory / f"{phase}.answers").stat().st_size
            if n != REQUESTS:
                raise ValueError(f"{cell}: incomplete {phase} stream")
            result[f"{phase}_checked"] = n
        generated, = read_rows(directory / "workload.tsv")
        if any(saved[k] != v for k, v in generated.items() if k not in {"forward_checked", "graph_load_ns"}):
            raise ValueError(f"{cell}: workload statistics mismatch")
    print(graph, profile, "verified", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=OUTPUT)
    parser.add_argument("--output", type=Path, default=CACHE / "short-truth.tsv")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--esti", type=Path, default=ROOT / "cache/esti/libesti-fault.so")
    args = parser.parse_args()
    CACHE.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as stage:
        binary = Path(stage) / "lifetime"
        subprocess.run([*COMPILER, HERE / "lifetime.cpp", "-o", binary, args.esti.resolve()], check=True)
        frozen = {}
        for graph in reversed(GRAPHS):
            uniform, edges, spec, sha = inputs(graph)
            frozen[graph] = input_identity(uniform, spec, sha), edges, spec["nodes"]
        with ThreadPoolExecutor(max_workers=args.jobs) as executor:
            tasks = {(g, p): executor.submit(verify_cell, binary, args.data, g, p, frozen[g])
                     for g, p in product(reversed(GRAPHS), reversed(PROFILES))}
            rows = [tasks[cell].result() for cell in product(GRAPHS, PROFILES)]
        for row in rows:
            row.update(oracle_sha256=digest(HERE / "forward_truth.hpp"),
                       generator_sha256=digest(HERE / "lifetime.cpp"), binary_sha256=digest(binary))
        args.output.parent.mkdir(exist_ok=True, parents=True)
        publish(args.output, rows)


if __name__ == "__main__":
    main()
