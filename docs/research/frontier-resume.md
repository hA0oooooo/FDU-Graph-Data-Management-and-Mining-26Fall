# Complete-frontier resumption

Experiments use the frozen mixed benchmarks, disjoint training and validation
sources, one CPU and five independently fitted deployment pairs. A query batch
is warmed once and timed five times. The median batch time determines mean query
latency. Answer and mechanism replay runs outside the timer.

The experimental search builds at most two complete reverse layers at the target
and stops before a layer requiring more than 256 edge scans. For reverse radius
(b), a valid path meets the reverse ball by forward depth (k-b). The search
settles forward states in increasing hop count. At an indexed vertex whose target
lies outside its complete radius-(h) ball, any successful shortest suffix must
leave through a vertex at exact distance (h). The search may therefore replace
the expansion by those vertices at depth (j+h), provided the jump stays within
the forward horizon. The ordinary edge expansion handles all other unresolved
states. A vertex reached earlier dominates a later arrival.
Both experimental modes fall back to the original exact query before exceeding
4,096 original-edge scans plus frontier probes. The query table also counts
fallbacks and includes any fallback edge scans in the total.

| Mode | Configuration |
| --- | --- |
| adaptive-demand | Original index and query kernel, fitted within four bytes per vertex |
| frontier-off | Original fixed distance tables, experimental search with ordinary expansions |
| frontier-fixed | Same fixed distance tables and experimental search with complete-frontier jumps, reports additional space |
| frontier-budget | Filters the original training candidate pool by distance-table plus frontier bytes, then selects by experimental validation time within four bytes per vertex |

The fixed mode isolates query effects. Its total service cost is left blank
because the fixed fit did not include frontier materialization. The budget mode
includes materialization and validation in its independent fit. Only outgoing
frontiers are materialized because forward search executes the jumps. Reverse
preprocessing and edge scans are identical in the two experimental search modes.

Run from the Linux checkout with the datasets prepared using the repository's
data workflow. Choose an allowed CPU and a process address-space limit in GiB.

```sh
g++ -O2 -std=c++17 tests/frontier.cpp -o /tmp/frontier-check
/tmp/frontier-check
python3 src/radius/frontier_benchmark.py --stage pilot --output output/frontier-resume/pilot-capped --cpu 0
python3 src/radius/frontier_benchmark.py --stage full --output output/frontier-resume/full --cpu 0
python3 src/radius/frontier_benchmark.py --output output/frontier-resume/pilot-capped --verify
python3 src/radius/frontier_benchmark.py --output output/frontier-resume/full --verify
```

Published tables can be checked with `python3 tests/check_frontier_benchmark.py output/frontier-resume/full`. Add `--receipts` when local process receipts are available.

The receipt verifier checks complete method/pair coverage, frozen workload hashes, all
receipt file hashes, answers against independent frozen labels, and regenerates
each published row and paired comparison. Original graphs are checked against
their manifests when starting a run. Process receipts and data are kept locally.
``main.tsv`` records deployments and ``comparison.tsv`` reports paired percentage
changes, with positive values denoting lower time than the named reference.

## Results

The [three-graph pilot](../../output/frontier-resume/pilot-capped/comparison.tsv)
covered 60 deployments and 1,337,600 checked answers. The independent
[15-graph run](../../output/frontier-resume/full/comparison.tsv) covered 300
deployments and 6,209,220 checked answers, with zero mismatches. The
[deployment table](../../output/frontier-resume/full/main.tsv) and
[protocol](../../output/frontier-resume/full/protocol.json) identify frozen
inputs, builds, timing parameters and receipt hashes.

- With the same distance tables and experimental kernel, enabling jumps
  improved median paired query time on 6 of 15 graphs. The largest improvement
  was 3.66%, below the 5% threshold. The fixed-index replay executed 10,443 jumps
  across ArXiv-sub, wiki-Vote and web-BerkStan.
- The equal-budget variant recorded zero jumps on the frozen test workloads.
  Relative to the original adaptive-demand deployment, its median paired
  query latency and million-query total cost were higher on all 15 graphs.
- With jumps disabled, the experimental kernel was also slower than the
  original on all 15 graphs. The extra search work and restart behavior
  therefore matter when assessing the deployable method, even though the
  fixed-index comparison isolates the effect of the jump itself.

All timed methods ran in WSL on CPU 0 with the same 48 GiB process
address-space limit. The pilot used the workspace mount and the formal run used
the native Linux filesystem, with each stage's controls rerun in that stage.
WSL used Python 3.10 with a local streaming SHA-256 compatibility shim for
the repository's Python 3.11 file-digest API. These results support retaining
the implementation as an experiment branch. The tested prototype did not
meet the performance criterion for changing the main query path.
