# Joint hotspot and radius selection

The original method ranks hotspots by uncached training edge scans and chooses
radii for that fixed Top-12 pool. This experiment uses the same exact query
kernel and complete directed distance tables. It tests a wider Top-48 pool
and whether training replay with the current index changes the next choice.

| Method | Candidate pool | Training estimates | Radius choices |
| --- | --- | --- | --- |
| adaptive-demand | Top 12 | Static | Per direction |
| wide-static | Top 48 | Static | Per direction |
| wide-fixed | Top 48 | Updated after each action | One common positive radius |
| wide-joint | Top 48 | Updated after each action | Per direction |
| bibfs | None | None | No index |

Each dynamic build accepts at most 12 actions. A zero radius allows activation,
and a positive radius allows an increase to any supported complete layer.
Each action scores estimated saved scans divided by additional index bytes.
Common radius selection maximizes the initial static scan proxy over candidate
radii 1 through 5. Timing-based validation compares the empty, first and last
configurations. Dynamic replay keeps the same candidate pool as wide-static.
The comparisons measure the value of changing score estimates for a fixed pool.

## Protocol and reproduction

Use the prepared graph workflow and Python 3.11 or later on Linux. Replace
CPU 0 with an allowed CPU. All methods run serially on one CPU, with five
interleaved deployment pairs and 48 GiB process address-space limits. Each query
process warms one batch, measures five complete batches and verifies every
answer against the frozen mixed-threshold workload. The graph reader uses
canonical tab-separated edges after input SHA-256 verification. Setup and graph
loading are outside the query timer.

```sh
g++ -O3 -std=c++17 src/radius/hotspot.cpp -o /tmp/joint-hotspot
python3 tests/check_joint_fit.py /tmp/joint-hotspot
python3 src/radius/joint_benchmark.py --stage pilot --output output/joint-root-radius/pilot --cpu 0
python3 src/radius/joint_benchmark.py --stage full --output output/joint-root-radius/full --cpu 0
python3 src/radius/joint_benchmark.py --output output/joint-root-radius/pilot --verify --receipts
python3 src/radius/joint_benchmark.py --output output/joint-root-radius/full --verify --receipts
```

The pilot covers BerkStan, wiki-Talk and p2p-Gnutella31 under 1, 2, 4
and 8 bytes per vertex and under the 4-byte paired scan cap. The full run
covers all 15 graphs at 4 bytes per vertex. BiBFS runs in every pairing.
The scan cap comes from the uncapped same-pair Top-12 build. A capped
build stops before an adjacency row if the remaining budget cannot cover
the row, even when a search might have met the other side during that row.
Charges use the actually scanned edges. An interrupted probe produces no
selectable partial profile. Validation retains a completed configuration,
and complete validation timings take precedence when available.

The run writes the deployment and comparison TSVs, protocol, action traces,
grouped query counters and pilot counterfactuals. Static actions retain their
predictions and use NA for the counterfactual replay field. Dynamic actions
record before/after training scans and their signed difference. The separate
pilot diagnostic replays the selected action and up to two alternatives
from the same state for each of the first three decisions. Its scans are
reported separately from formal build work. Local process receipts contain
query answers, fitted radii and artifact hashes. Omit `--receipts` to verify
the public deployment tables and summaries without local process artifacts.

Compare wide-static to adaptive-demand for the effect of the pool, wide-joint
to wide-static for replay and wide-joint to wide-fixed for independent radii.
Interpret total cost at the frozen batch, one million and one billion
queries. The latter two are extrapolations. A positive improvement of at
least 5% with at least four of five favorable pairs meets the existing
practical threshold.

The supplementary matched-action replay reconstructs the first equally long
prefix of wide-static and wide-joint for pilot pair 1, then checks frozen
training and benchmark answers and scans. It controls the action count while
preserving each selector's action sequence. Index space used by the prefixes
is reported separately. The formal wide-joint versus wide-static comparison
also includes their different stopping rules and validation outcomes.

```sh
python3 src/radius/joint_action_audit.py --pilot output/joint-root-radius/pilot --cpu 0
python3 tests/check_joint_traces.py output/joint-root-radius/pilot
python3 tests/check_joint_traces.py output/joint-root-radius/full
```

## Three-graph pilot

The pilot completed 375 deployments, including 75 BiBFS controls, and checked
8,360,000 answers with zero mismatches. The
[paired table](../../output/joint-root-radius/pilot/comparison.tsv) includes all
five regimes. At two bytes per vertex, wide-joint reduced the BerkStan
million-query cost by 8.74% at the paired median, with three favorable pairs.
At four bytes per vertex with the matched scan cap, all Top-48 methods stopped
in probing on BerkStan and wiki-Talk and produced empty indexes. The capped
wiki-Talk wide-joint run cost 22.47% less than the corresponding capped Top-12
deployment at one million queries, while costing 13.57% more than same-session
BiBFS. The work cap result demonstrates the cost of probing the wider pool
and the effect of falling back to an empty index.

The [matched-length replay](../../output/joint-root-radius/pilot/matched-actions.tsv)
used 12 actions per selector on each pilot graph. Wide-joint and wide-static
scanned exactly the same number of benchmark edges on all three graphs. On
p2p-Gnutella31, wide-joint used 11,314 bytes versus 11,687 and saved one
training scan. The [marginal score audit](../../output/joint-root-radius/pilot/action-scores.tsv)
covered 27 actions in nine decision rounds. The selected action had the
highest realized scans saved per extra byte among the checked alternatives in
seven rounds, counting ties. The audit samples two alternatives per round.

## Formal 15-graph results

The formal run completed 300 experimental and 75 BiBFS deployments. The
[deployment table](../../output/joint-root-radius/full/main.tsv) and
[paired comparisons](../../output/joint-root-radius/full/comparison.tsv)
cover 7,761,525 checked answers with zero mismatches.

- Wide-static had lower median million-query cost than Top-12 on one graph.
  It did not meet the practical threshold on any graph.
- Wide-joint beat wide-static and wide-fixed on cit-Patents at the
  million-query horizon. The paired median reductions were 23.50% and
  14.49%, with five and four favorable pairs, respectively.
- Against Top-12, wide-joint lowered median million-query cost on three
  graphs. None met the practical threshold. Its best paired median reduction
  was 14.68% on cit-Patents, with three favorable pairs. Against BiBFS,
  wiki-Vote met the million-query threshold with an 8.16% reduction and five
  favorable pairs.
- Across 75 deployments per method, median build time was 7.63 ms for
  Top-12 and 20.46 ms for wide-joint. Median probe scans were 336,909 for
  Top-12 and 1,068,971 for each Top-48 method. These medians describe the
  deployment distribution and the comparison table reports paired effects.

All measurements ran on the same WSL environment, pinned to CPU 0. Python
3.10 used a local streaming SHA-256 compatibility shim for the repository's
Python 3.11 file-digest API. The data support preserving the work as an
experimental branch. The tested joint-selection pipeline did not show
repeatable end-to-end improvement over the main implementation under the
formal protocol.
