"""Check published radius measurements, or additionally audit all local process receipts."""
import argparse
import csv
import hashlib
import itertools
import json
import math
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/adaptive-radius/benchmark"
PRIOR = OUT.parent / "demand-profile"
WORK = ROOT / "dataset/workloads"
MAIN = ("web-BerkStan", "wiki-Talk", "p2p-Gnutella31", "wiki-Vote")
BUDGET_GRAPHS = ("web-BerkStan", "wiki-Talk", "email-EuAll")
FIXED = (*MAIN, "web-Google", "ER-2048-dense")
METHODS = ("bibfs", "adaptive-demand", "uniform-global")
CAPPED = ("adaptive-demand-3", "uniform-global-3")
EXTERNAL = ("kreach", "vcrea-plus")
BUILDERS = ("adaptive-full", "adaptive-global", "adaptive-demand")
BUDGETS = ("1", "2", "4", "8")
PAIRS = ("1", "2", "3", "4", "5")
SPLITS = ("holdout-1", "holdout-2", "holdout-3")
GROUPS = set(itertools.product(("2", "4", "6"), ("within", "beyond", "unreachable")))
KEY = ("session", "graph", "budget_bpv", "method", "pair", "split")
HASH_FIELDS = ("config_sha256", "candidate_sha256", "table_sha256")
FIT_FIELDS = (*HASH_FIELDS, "build_s", "index_bytes", "candidates", "probe_scans",
              "training_s", "probe_s", "choose_s", "validation_s", "encode_s", "build_peak_kib")
FIT_FILES = {"fit.tsv", "radii.tsv", "candidates.tsv", "directions.tsv", "validation.tsv", "peak_kib.txt"}
QUERY_FILES = {"query.tsv", "answers.tsv", "details.tsv", "groups.tsv", "mechanism.tsv", "peak_kib.txt"}


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


@cache
def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def keyed(records, fields, expected=None):
    result = {tuple(r[k] for k in fields): r for r in records}
    assert len(result) == len(records), ("duplicate row", fields)
    if expected is not None:
        assert result.keys() == expected, ("missing", expected - result.keys(), "extra", result.keys() - expected)
    return result


def matrix():
    measured = set(itertools.product(("main",), MAIN, ("4",), (*METHODS, *CAPPED), PAIRS, ("benchmark",)))
    measured.update(itertools.product(("main",), ("wiki-Vote",), ("4",), EXTERNAL, PAIRS, ("benchmark",)))
    measured.update(itertools.product(("main",), BUDGET_GRAPHS, BUDGETS, METHODS, PAIRS, ("benchmark",)))
    measured.update(itertools.product(("repeat",), ("p2p-Gnutella31", "wiki-Talk"), ("4",), METHODS, PAIRS, ("benchmark",)))
    transfers = set(itertools.product(("main",), BUDGET_GRAPHS, BUDGETS, METHODS, PAIRS, SPLITS))
    fixed = set(itertools.product(("fixed",), FIXED, ("4",), BUILDERS, ("1",), ("benchmark",)))
    return measured, transfers, fixed


def partitions(d, k):
    return "unreachable" if d < 0 else "beyond" if d > k else "within"


@cache
def requests(graph, split):
    folder = WORK / graph
    if split != "benchmark":
        folder = (PRIOR if graph == "email-EuAll" else OUT) / "workloads" / graph
    path = folder / f"{split}.tsv"
    return rows(path), digest(path)


@cache
def benchmark_distribution(graph):
    truth, _ = requests(graph,"benchmark")
    return Counter((q["k"],partitions(int(q["d"]),int(q["k"]))) for q in truth)


def read_groups(records):
    return keyed(records, ("k", "class"), GROUPS)


def check_groups(record, groups):
    for (k, category), group in groups.items():
        n, positives, scans, lookups, yes, pruned, unresolved = (int(group[name]) for name in
                ("queries", "positives", "scans", "lookups", "certified_true", "pruned", "unresolved"))
        assert min(n, positives, scans, lookups, yes, pruned, unresolved) >= 0
        assert positives == (n if category == "within" else 0) and yes <= positives
        assert lookups == yes + pruned + unresolved
        if not n:
            assert scans == lookups == 0
        if int(record["index_bytes"]) == 0:
            assert lookups == 0
    for field in ("queries", "scans", "certified_true"):
        assert sum(int(g[field]) for g in groups.values()) == int(record[field]), field


def public_tables(protocol):
    expect_main, expect_transfer, expect_fixed = matrix()
    main = keyed(rows(OUT/"main.tsv"), KEY, expect_main)
    transfer = keyed(rows(OUT/"transfer.tsv"), KEY, expect_transfer)
    fixed = keyed(rows(OUT/"fixed-construction.tsv"), KEY, expect_fixed)
    sizes = {r["graph"]: int(r["nodes"]) for r in rows(ROOT/"dataset/graph_stats.tsv")}
    assert tuple(protocol[k] for k in ("threads", "memory_gib", "pairs", "warmup", "batches")) == (1,48,5,1,5)
    assert isinstance(protocol["cpu"], int) and protocol["cpu"] >= 0
    all_records = {**main, **transfer, **fixed}
    layers = defaultdict(list)
    for row in rows(OUT/"mechanism.tsv"):
        layers[tuple(row[f] for f in KEY)].append(row)
    assert layers.keys() == {k for k in (*main, *transfer) if k[3] not in EXTERNAL}
    bins = {k:read_groups(v) for k,v in layers.items()}
    orders = defaultdict(list)
    for key,r in all_records.items():
        session, graph, budget, method, pair, split = key
        inputs = protocol["graph_inputs"][graph]
        assert r["graph_sha256"] == inputs["graph_sha256"] and int(r["nodes"]) == sizes[graph]
        assert int(r["mismatches"]) == 0 and int(r["ready_kib"]) > 0
        assert float(r["build_s"]) >= 0 and int(r["batch_ns"]) > 0
        assert math.isclose(float(r["mean_us"]), int(r["batch_ns"])/(1000*int(r["queries"])), rel_tol=1e-12)
        if split == "benchmark":
            truth, query_hash = requests(graph, split)
            assert r["query_sha256"] == inputs["benchmark"] == query_hash and int(r["queries"]) == len(truth)
        else:
            manifest = protocol["holdouts"][graph][split]
            assert (r["query_sha256"], int(r["queries"]), int(r["sources"])) == (
                    manifest["sha256"], manifest["queries"], manifest["sources"])
            training = main[(*key[:-1], "benchmark")]
            assert all(r[f] == training[f] for f in FIT_FIELDS)
            for cls in ("within","beyond","unreachable"):
                assert sum(int(bins[key][k,cls]["queries"]) for k in ("2","4","6")) == manifest[cls]
        if method in EXTERNAL:
            assert graph == "wiki-Vote" and int(r["cap_enforced"]) == 0 and int(r["index_bytes"]) > 0
        else:
            assert int(r["cap_enforced"]) == 1 and 0 <= int(r["index_bytes"]) <= sizes[graph]*int(budget)
        if key in main:
            orders[session,graph,budget,pair].append(int(r["position"]))
        if method in CAPPED:
            full = main[session,graph,budget,method[:-2],pair,split]
            assert int(r["candidates"]) == min(3,int(full["candidates"]))
        if key in bins:
            check_groups(r,bins[key])
            if split=="benchmark":
                counts=benchmark_distribution(graph)
                assert all(int(group["queries"])==counts[bucket] for bucket,group in bins[key].items())
    assert all(sorted(v) == list(range(1,len(v)+1)) for v in orders.values())
    old = keyed([r for r in rows(PRIOR/"construction.tsv") if r["pair"]=="1"], ("graph","method"))
    for key,r in fixed.items():
        assert all(r[k]==old[r["graph"],r["method"]][k] for k in (*HASH_FIELDS,"index_bytes","probe_scans"))
    for graph in FIXED:
        assert len({r["details_sha256"] for r in fixed.values() if r["graph"]==graph})==1
    return all_records, bins


@cache
def receipt(folder, expected_files):
    rc = json.loads((folder/"receipt.json").read_text())
    assert rc["files"].keys() == set(expected_files), folder
    assert all(digest(folder/name)==v for name,v in rc["files"].items()), folder
    return rc


def holdout_sources(protocol):
    for graph in BUDGET_GRAPHS:
        work = WORK/graph
        excluded=set()
        for path in work.rglob("*.tsv"):
            excluded.update(int(r["s"]) for r in rows(path) if "s" in r)
        prior=work/"prior-sources.txt"
        if prior.exists():
            excluded.update(map(int,prior.read_text().split()))
        folder=(PRIOR if graph=="email-EuAll" else OUT)/"workloads"/graph
        assert set(map(int,(folder/"excluded.txt").read_text().split())) == excluded
        for split in SPLITS:
            truth,h = requests(graph,split)
            sources={int(r["s"]) for r in truth}
            manifest=protocol["holdouts"][graph][split]
            assert (h,len(truth),len(sources))==(manifest["sha256"],manifest["queries"],manifest["sources"])
            assert not sources & excluded, (graph,split)
            excluded.update(sources)


@cache
def training_histogram(graph):
    path=OUT.parent/"hotspot/diagnostics"/graph/"hotspots.tsv"
    return {(r["root"],r["direction"],int(r["remaining"])):int(r["scanned_edges"])
            for r in rows(path) if r["split"]=="train" and r["pool"]=="trace"}


def verify_fit(folder, row, protocol):
    rc=receipt(folder, frozenset(FIT_FILES))
    actual=rows(folder/"fit.tsv")[0]
    assert all(float(v)==float(row[f]) for f,v in actual.items()), folder
    assert rc["identity"]["inputs"] == protocol["graph_inputs"][row["graph"]]
    assert (rc["identity"]["method"],rc["identity"]["budget_bpv"]) == (row["method"],int(row["budget_bpv"]))
    assert (digest(folder/"radii.tsv"),digest(folder/"candidates.tsv"),rc["table_sha256"]) == tuple(row[f] for f in HASH_FIELDS)
    assert int((folder/"peak_kib.txt").read_text())==int(row["build_peak_kib"])
    if row["method"] not in CAPPED:
        return
    full_folder=folder.parents[2]/row["method"][:-2]/folder.parent.name/"fit"
    full=rows(full_folder/"validation.tsv")
    roots=rows(full_folder/"radii.tsv")
    assert [r["root"] for r in roots] == [r["root"] for r in rows(folder/"radii.tsv")]
    hist=training_histogram(row["graph"])
    def score(pos):
        config=list(map(int,full[pos]["radii"].split()))
        gain=sum(hist[roots[i//2]["root"],("in","out")[i%2],r] for i,h in enumerate(config) for r in range(1,h+1))
        return (-gain,int(full[pos]["bytes"]),pos)
    keep=[0,*sorted(sorted(range(1,len(full)),key=score)[:2])]
    selected=[full[i]["radii"].split() for i in keep]
    assert not any(map(int,selected[0]))
    for name in ("candidates.tsv","validation.tsv"):
        assert [r["radii"].split() for r in rows(folder/name)] == selected, folder


def review_processes(records, bins, protocol):
    holdout_sources(protocol)
    assert digest(ROOT/"cache/radius/benchmark/hotspot")==protocol["binary_sha256"]
    frozen=json.loads((OUT/"frozen.json").read_text())
    fits={str(Path(row["raw_path"]).parent.relative_to(OUT.relative_to(ROOT))): row
          for k,row in records.items() if k[0]!="fixed" and k[-1]=="benchmark" and k[3] not in EXTERNAL}
    assert frozen.keys()==fits.keys()
    for unit,built in frozen.items():
        assert all(str(built[f])==fits[unit][f] for f in FIT_FIELDS), unit
    for graph, inputs in protocol["graph_inputs"].items():
        assert digest(ROOT/"dataset/prepared"/f"{graph}.edges") == inputs["graph_sha256"]
        assert all(digest(WORK/graph/f"{name}.tsv")==inputs[name] for name in ("train","validation","benchmark"))
    processes=set()
    for key,r in records.items():
        session,graph,budget,method,pair,split=key
        truth, digest_query=requests(graph,split)
        assert digest_query==r["query_sha256"]
        if method in EXTERNAL:
            folder=OUT/"anchors"/graph/method/f"pair-{pair}"
            rc=receipt(folder,frozenset({"answers.tsv","peak_kib.txt","metrics.tsv","build.log"}))
            identity=rc["identity"]
            assert [identity[k] for k in ("cpu","threads","memory_bytes","warmup","repeats")] == [protocol["cpu"],1,48*2**30,1,5]
            assert (identity["graph_sha256"],identity["query_sha256"],identity["method"],identity["pair"]) == (
                    r["graph_sha256"],r["query_sha256"],method,int(pair))
            request_text="".join(f"{q['s']}\t{q['t']}\t{q['k']}\n" for q in truth)
            assert rc["requests_sha256"] == hashlib.sha256(request_text.encode()).hexdigest()
            assert all(str(v)==r[k] for k,v in rc["metrics"].items())
            assert rc["thresholds"] == [2,4,6] and rc["raw"]["query_repeats"] == 5
            assert digest(folder/"answers.tsv") == r["answers_sha256"]
        else:
            folder=ROOT/r["raw_path"]
            rc=receipt(folder,frozenset(QUERY_FILES))
            identity=rc["identity"]
            assert all(str(identity[f])==r[f] for f in KEY)
            assert (identity["graph_sha256"],identity["query"],identity["config"],identity["table"]) == (
                    r["graph_sha256"],digest_query,r["config_sha256"],r["table_sha256"])
            assert rc["table_sha256"] == r["table_sha256"] and digest(folder/"details.tsv")==r["details_sha256"]
            qrow=rows(folder/"query.tsv")[0]
            assert qrow["batch_ns"]==r["batch_ns"] and int(qrow["repeats"])==5 and qrow["ready_rss_kib"]==r["ready_kib"]
            assert int((folder/"peak_kib.txt").read_text())==int(r["query_peak_kib"])
            if split=="benchmark" and method!="bibfs":
                verify_fit(folder.parent/"fit",r,protocol)
                processes.add(folder.parent/"fit")
            local=read_groups(rows(folder/"mechanism.tsv"))
            check_groups(r,local)
            if key in bins:
                assert all(all(value==bins[key][bucket][f] for f,value in group.items())
                           for bucket,group in local.items())
            else:
                original=PRIOR/"construction"/graph/method/"pair-1/query/details.tsv"
                assert digest(original)==r["details_sha256"]
            grouped=defaultdict(lambda:[0,0,0])
            with (folder/"details.tsv").open() as stream:
                details=csv.reader(stream,delimiter="\t")
                assert next(details)==["yes","route","scans"]
                for q,(answer,route,scans) in zip(truth,details,strict=True):
                    cls=partitions(int(q["d"]),int(q["k"]))
                    assert int(answer)==(cls=="within")
                    n=grouped[q["k"],cls]
                    n[0]+=1
                    n[1]+=int(scans)
                    n[2]+=(route=="U")
            for bucket,group in local.items():
                assert grouped[bucket]==[int(group[f]) for f in ("queries","scans","certified_true")]
        processes.add(folder)
        with (folder/"answers.tsv").open() as stream:
            assert next(stream).strip()=="yes"
            for q,line in zip(truth,stream,strict=True):
                assert int(line)==(0 <= int(q["d"]) <= int(q["k"])), key
    assert not list(OUT.rglob("*.pending")), "unfinished measurement"
    actual={p.parent for p in OUT.rglob("receipt.json")}
    assert actual==processes, (actual-processes,processes-actual)
    return len(processes)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipts",action="store_true",help="also check local raw graphs, holdouts, answers and receipts")
    args=parser.parse_args()
    protocol=json.loads((OUT/"protocol.json").read_text())
    records,bins=public_tables(protocol)
    counts=Counter("fixed" if k[0]=="fixed" else "deployment" if k[-1]=="benchmark" else "holdout" for k in records)
    print("Verified table rows:",dict(counts), "mechanism groups:",len(bins)*len(GROUPS))
    if args.receipts:
        count=review_processes(records,bins,protocol)
        print("Verified local process receipts:",count, "query decisions:",sum(int(r["queries"]) for r in records.values()))


if __name__=="__main__":
    main()
