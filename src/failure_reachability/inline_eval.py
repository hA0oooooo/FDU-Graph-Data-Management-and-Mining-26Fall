"""Frozen-input, paired Direct-Rank record-layout experiment."""
import argparse
import csv
import itertools
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from review_eval import FLAGS, HERE, MEMORY, ROOT, digest, records

BASE = Path("cache/failure-reachability")
CURVES = BASE / "break-even/curves"
CROSS = BASE / "showcase/cross"
WORK = BASE / "inline"
RESULTS = Path("output/failure-reachability/inline")
PRIMARY = {"email-Eu-core-1": 873571, "email-Eu-core-2": 873593, "soc-Pokec-1": 873553}
CASES = {f"{g}-{i}": (g, CURVES/g/f"group-{i}") for g in
         ("email-Eu-core", "web-Google", "cit-Patents") for i in (1, 2)}
CASES.update({f"{g}-1": (g, CROSS/g/"group-1") for g in
              ("soc-Pokec", "web-BerkStan", "soc-LiveJournal1", "wiki-Talk")})
CASES["wiki-active"] = ("wiki-Talk", CROSS/"wiki-active-support/wiki-Talk/group-1")
LAYOUTS = ("fixed", "legacy", "split", "inline", "packed", "inline-packed")
KEY = ("source", "target", "k", "failed")


def write(path, rows):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def read_json(path):
    return json.loads(path.read_text())


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def key(row):
    return tuple(int(row[k]) for k in KEY)


def flipped(row):
    return int(row["original"]) <= int(row["k"]) < int(row["deleted"])


def launch(cpu, cmd, **kwargs):
    subprocess.run(["taskset", "-c", str(cpu), "prlimit", f"--as={MEMORY}", "--", *cmd],
                   check=True, **kwargs)


def fresh_input(case, cpu):
    graph, group = CASES[case]
    meta = read_json(Path(f"dataset/frozen/{graph}.json"))
    target = WORK/"input"/case
    target.mkdir(parents=True, exist_ok=True)
    binary = CROSS/"workload"
    assert digest(binary) == read_json(CROSS/"protocol.json")["binaries"]["workload"]
    launch(cpu, [binary, str(meta["nodes"]), f"dataset/prepared/{graph}.edges", group/"sources.txt",
                 "6", str(PRIMARY[case]), target, "generate", "80"])
    save(target/"fresh.json", dict(source_sha256=digest(group/"sources.txt"), generator=digest(binary),
         seed=PRIMARY[case], graph_sha256=meta["edges_sha256"],
         files={name:digest(target/name) for name in ("natural.tsv", "flip-50.tsv")}))


def freeze(case):
    graph, group = CASES[case]
    work = WORK/"evaluation"/case
    work.mkdir(parents=True, exist_ok=True)
    meta = read_json(Path(f"dataset/frozen/{graph}.json"))
    edges = Path(f"dataset/prepared/{graph}.edges")
    sources = group/"sources.txt"
    graph_hash, source_hash = digest(edges), digest(sources)
    assert graph_hash == meta["edges_sha256"]
    curves = CURVES in group.parents
    receipt = read_json((group.parent if curves else group)/"receipt.json")
    expected = (receipt["groups"][int(case[-1])-1]["source_sha256"] if curves else receipt["sources_sha256"])
    assert graph_hash == receipt["graph_sha256"] and source_hash == expected
    files = {}
    used = set()
    manifest = dict(case=case, graph=graph, graph_sha256=graph_hash, sources_sha256=source_hash,
                    sources=len(sources.read_text().split()), profiles={}, unavailable={})

    def register(label, path, expected_hash, fresh=False):
        assert digest(path) == expected_hash
        rows = records(path)
        original_keys = {key(r) for r in rows}
        prior_overlap = len(original_keys & used)
        if fresh:
            chosen, seen = [], set(used)
            for row in rows:
                token = key(row)
                if token not in seen:
                    seen.add(token)
                    chosen.append(row)
            rows = chosen
        dest = work/(label+".tsv")
        write(dest, rows)
        files[label] = dest
        manifest["profiles"][label] = dict(raw_sha256=expected_hash, sha256=digest(dest),
            raw_distinct=len(original_keys), raw_overlap_with_earlier=prior_overlap, rows=len(rows),
            distinct=len({key(r) for r in rows}), flips=sum(map(flipped,rows)))
        used.update(map(key, rows))

    for label in ("natural", "flip-50"):
        if curves:
            cert = read_json(group/(label+".json"))
            expected_hash = cert["workload_sha256"]
        else:
            cert = receipt["profiles"].get(label, {"status":"not-in-cohort"})
            expected_hash = cert.get("input_sha256")
        if cert["status"] != "verified":
            manifest["unavailable"][label] = cert["status"]
            continue
        file = (group/"natural-flow/natural-unique.tsv" if label=="natural" else
                group/("stress-flow/flip-50.tsv" if curves else "pressure-input-exact.tsv"))
        register(label, file, expected_hash)
    if case in PRIMARY:
        fresh = WORK/"input"/case
        cert = read_json(fresh/"fresh.json")
        assert (cert["graph_sha256"],cert["source_sha256"],cert["seed"],cert["generator"])==(
            graph_hash, source_hash, PRIMARY[case], read_json(CROSS/"protocol.json")["binaries"]["workload"])
        manifest["holdout_seed"] = cert["seed"]
        for label in ("natural", "flip-50"):
            name = label+".tsv"
            register("holdout-"+label, fresh/name, cert["files"][name], fresh=True)
    warm = group/("stress-flow/natural.tsv" if curves else "warm.tsv")
    warm_rows = [r for r in records(warm) if key(r) not in used][:256]
    if not warm_rows:
        warm_rows = [r for r in records(group/"stress-flow/repeated.tsv") if key(r) not in used][:256]
    assert warm_rows and not {key(r) for r in warm_rows} & used
    write(work/"warm.tsv", warm_rows)
    manifest.update(warm_rows=len(warm_rows), warm_sha256=digest(work/"warm.tsv"),
                    warm_exact_overlap=0)
    save(work/"input.json", manifest)
    return work, meta["nodes"], edges, sources, files


def restore(case, cpu):
    from break_even import freeze_unique
    from showcase_cross import freeze_pressure, select_warm
    book = read_json(RESULTS/"layout-inputs.json")
    spec = book["cases"][case]
    recipe = spec["recipe"]
    graph = spec["graph"]
    edges = Path(f"dataset/prepared/{graph}.edges")
    assert digest(edges)==spec["graph_sha256"]
    assert digest(HERE/"review_queries.cpp")==book["oracle_source_sha256"]
    work = WORK/"restored"/case
    work.mkdir(parents=True,exist_ok=True)
    sources = work/"sources.txt"
    sources.write_text("".join(f"{s}\n" for s in recipe["source_ids"]))
    assert digest(sources)==spec["sources_sha256"]
    oracle = work/"workload"
    subprocess.run(["g++",*FLAGS,HERE/"review_queries.cpp","-o",oracle],check=True)
    n = read_json(Path(f"dataset/frozen/{graph}.json"))["nodes"]
    def generate(folder, seed, count):
        dest=work/folder
        dest.mkdir(exist_ok=True)
        launch(cpu,[oracle,str(n),edges,sources,str(book["cap"]),str(seed),dest,"generate",str(count)])
        return dest
    old={}
    if recipe["natural_per_source"]:
        base=generate("natural-flow",recipe["natural_seed"],recipe["natural_per_source"])
        old["natural"]=base/"natural-unique.tsv"
        freeze_unique(base/"natural.tsv",old["natural"],spec["profiles"]["natural"]["rows"])
    stress=generate("stress-flow",recipe["pressure_seed"],80)
    warm=stress/"natural.tsv"
    if recipe["family"]=="curves":
        old["flip-50"]=stress/"flip-50.tsv"
    else:
        if freeze_pressure(stress,work):
            old["flip-50"]=work/"pressure-input-exact.tsv"
        warm=work/"disjoint-warm.tsv"
        select_warm(stress/"natural.tsv",old.values(),warm)
    if case in PRIMARY:
        extra=generate("holdout-flow",spec["holdout_seed"],80)
        old.update({"holdout-"+label:extra/(label+".tsv") for label in ("natural","flip-50")})
    used=set()
    for label,path in old.items():
        cert=spec["profiles"][label]
        assert digest(path)==cert["raw_sha256"]
        rows=records(path)
        if label.startswith("holdout"):
            retained=[]
            for row in rows:
                q=key(row)
                if q not in used:
                    retained.append(row)
                    used.add(q)
            rows=retained
        used.update(map(key,rows))
        write(work/(label+".tsv"),rows)
        assert digest(work/(label+".tsv"))==cert["sha256"]
    assert set(old)==set(spec["profiles"])
    selected=[r for r in records(warm) if key(r) not in used][:256]
    if not selected:
        selected=[r for r in records(stress/"repeated.tsv") if key(r) not in used][:256]
    write(work/"warm.tsv",selected)
    assert digest(work/"warm.tsv")==spec["warm_sha256"]
    save(work/"input.json",{k:v for k,v in spec.items() if k!="recipe"})
    return work


def restored_paths(case):
    work=WORK/"restored"/case
    spec=read_json(RESULTS/"layout-inputs.json")["cases"][case]
    files={label:work/(label+".tsv") for label in ("natural","flip-50","holdout-natural","holdout-flip-50")
           if label in spec["profiles"]}
    assert all(digest(path)==spec["profiles"][label]["sha256"] for label,path in files.items())
    assert digest(work/"sources.txt")==spec["sources_sha256"] and digest(work/"warm.tsv")==spec["warm_sha256"]
    edges=Path(f"dataset/prepared/{spec['graph']}.edges")
    assert digest(edges)==spec["graph_sha256"]
    return work,read_json(Path(f"dataset/frozen/{spec['graph']}.json"))["nodes"],edges,work/"sources.txt",files


def run_case(case, cpu, from_release=False):
    work, nodes, edges, sources, files = restored_paths(case) if from_release else freeze(case)
    names = list(files)
    arguments = list(itertools.chain.from_iterable(files.items()))
    for batch in (0, 1):
        target = work/f"batch-{batch}.tsv"
        with target.open("w") as out:
            launch(cpu, [WORK/"inline-eval", str(nodes), edges, sources, str(batch),
                         work/"warm.tsv", *arguments], stdout=out)
        rows = records(target)
        keys = {(r["profile"], r["layout"], int(r["round"])) for r in rows}
        assert keys == set(itertools.product(names, LAYOUTS, range(5))) and len(keys)==len(rows)
        assert all(int(r["batch"])==batch for r in rows)
    save(work/"verified.json", dict(binary_sha256=digest(WORK/"inline-eval"), cpu=cpu,
         batches={str(i):digest(work/f"batch-{i}.tsv") for i in (0, 1)}))


def summarize(output_dir, from_release=False, measurement_root=None, published=None):
    output_dir.mkdir(parents=True, exist_ok=True)
    base = measurement_root or WORK/("restored" if from_release else "evaluation")
    measures, scores, mechanisms, verification, gates, effects = [], [], [], [], [], []
    binary = published["binary_sha256"] if published else digest(WORK/"inline-eval")
    support = []
    for case, (graph, _) in CASES.items():
        work = base/case
        meta = read_json(work/"input.json")
        receipt = read_json(work/"verified.json")
        assert receipt["binary_sha256"] == binary
        verification.append(dict(case=case, input_sha256=digest(work/"input.json"), **receipt))
        for label, reason in meta["unavailable"].items():
            support.append(dict(graph=graph, cohort=case, profile=label, status=reason))
        for b in (0,1):
            raw = work/f"batch-{b}.tsv"
            assert digest(raw)==receipt["batches"][str(b)]
            rows = records(raw)
            for r in rows:
                measures.append(dict(graph=graph,cohort=case,**r))
            for profile, info in meta["profiles"].items():
                ident = dict(graph=graph,cohort=case,profile=profile)
                if b==0:
                    support.append(dict(**ident,status="verified"))
                p = [r for r in rows if r["profile"]==profile]
                refs = {int(r["round"]):r for r in p if r["layout"]=="fixed"}
                assert len(refs)==5 and all(int(r["requests"])==info["rows"] and
                    int(r["flips"])==info["flips"] for r in p)
                pathcols=("requests","yes","flips","rejected","empty","singleton","multi","interval_scans")
                assert all(len({r[k] for r in p})==1 for k in pathcols)
                if b==0:
                    row=refs[0]
                    num=lambda k:int(row[k])
                    assert sum(num(k) for k in ("rejected","empty","singleton","multi"))==num("requests")
                    mechanisms.append(dict(**ident,distinct=info["distinct"],**{k:row[k] for k in pathcols},
                        inline_descriptor_queries=num("singleton"),
                        overflow_queries=num("multi"),overflow_interval_scans=num("interval_scans")-num("singleton")))
                by_layout={}
                for layout in LAYOUTS:
                    rr=sorted((r for r in p if r["layout"]==layout),key=lambda r:int(r["round"]))
                    assert len(rr)==5 and len({r["index_B"] for r in rr})==1
                    n = int(rr[0]["requests"])
                    hot = [int(r["replay_ns"])/(n*int(r["passes"])) for r in rr]
                    cold = [int(r["onepass_ns"])/n for r in rr]
                    ratios = [int(r["replay_ns"])/int(refs[i]["replay_ns"]) for i,r in enumerate(rr)]
                    one = [int(r["onepass_ns"])/int(refs[i]["onepass_ns"]) for i,r in enumerate(rr)]
                    assert all(r["passes"]==refs[i]["passes"] for i,r in enumerate(rr))
                    space = 1-int(rr[0]["index_B"])/int(refs[0]["index_B"])
                    fmt=lambda a:round(a,6)
                    entry=dict(**ident,batch=b,layout=layout,distinct=info["distinct"],
                        measured_visits=n*int(rr[0]["passes"]),index_B=int(rr[0]["index_B"]),
                        saved_fraction=fmt(space),replay_ns_per_query=fmt(median(hot)),
                        first_traversal_ns_per_query=fmt(median(cold)),replay_ratio=fmt(median(ratios)),
                        replay_ratio_min=fmt(min(ratios)),replay_ratio_max=fmt(max(ratios)),
                        first_ratio=fmt(median(one)),first_ratio_min=fmt(min(one)),first_ratio_max=fmt(max(one)))
                    scores.append(entry)
                    by_layout[layout]=ratios
                    if case in PRIMARY and layout=="inline-packed":
                        gates.append(dict(**ident,batch=b,distinct=info["distinct"],flips=info["flips"],
                            saved_fraction=fmt(space),replay_ratio=fmt(median(ratios)),
                            passed=int(space>=0.30 and median(ratios)<=1.10)))
                for effect, a, d in (("inline-alone","inline","split"),("inline-with-packed","inline-packed","packed"),
                                   ("pack-alone","packed","split"),("pack-with-inline","inline-packed","inline")):
                    ratio=[x/y for x,y in zip(by_layout[a],by_layout[d])]
                    effects.append(dict(**ident,batch=b,contrast=effect,ratio=fmt(median(ratio)),
                        ratio_min=fmt(min(ratio)),ratio_max=fmt(max(ratio))))
                for effect, complement in (("inline-main","packed"),("pack-main","inline")):
                    factor = "inline" if effect=="inline-main" else "packed"
                    ratio = [math.sqrt((a/base)*(both/other)) for a,base,both,other in
                             zip(*(by_layout[k] for k in (factor,"split","inline-packed",complement)))]
                    effects.append(dict(**ident,batch=b,contrast=effect,ratio=fmt(median(ratio)),
                        ratio_min=fmt(min(ratio)),ratio_max=fmt(max(ratio))))
                ix=[a*b/(c*d) for a,b,c,d in zip(*(by_layout[k] for k in
                    ("inline-packed","split","inline","packed")))]
                effects.append(dict(**ident,batch=b,contrast="multiplicative-interaction",
                    ratio=fmt(median(ix)),ratio_min=fmt(min(ix)),ratio_max=fmt(max(ix))))
    expected={(case,p,b) for case in PRIMARY for p in ("natural","flip-50","holdout-natural","holdout-flip-50")
              for b in (0,1)}
    assert {(r["cohort"],r["profile"],r["batch"]) for r in gates}==expected
    for filename, table in (("layout-rounds",measures),("layout-summary",scores),("layout-paths",mechanisms),
                            ("layout-gate",gates),("layout-factorial",effects),("layout-support",support)):
        write(output_dir/(filename+".tsv"), table)
    compiler = published["compiler"] if published else subprocess.check_output(["g++","--version"],text=True).splitlines()[0]
    sources = published["source_sha256"] if published else {p.name:digest(p) for p in
            (HERE/"inline_eval.cpp",HERE/"inline_records.hpp",HERE/"variable_records.hpp",HERE/"rank.hpp")}
    save(output_dir/"layout-verification.json",dict(cap=6,layout_order=LAYOUTS,rounds_per_batch=5,batches=2,
        raw_query_files="Seven frozen directed graphs, fixed existing roots. Source, target, k and failed-edge ID define a request.",
        holdouts="New RNG seed; remove any exact request seen in either development stream or preceding holdout. Sources fixed.",
        first_traversal="One traversal after disjoint warm-up in a shared-graph benchmark; profile order rotates. Hardware caches are not flushed.",
        replay="At least one million visits to this exact stream after at least 250000 same-stream warm visits; not independent observations.",
        timing="Per cohort and batch, rebuild a shared fixed index. Fork a fresh child per layout per round; old and new encodings may coexist. Layout order rotates.",
        aggregates="Five paired round ratios per cohort, profile and batch. Extrema are observed spreads, not confidence bounds.",
        factorial="Conditional ratios and interaction are per round. Main effects are geometric means of the two conditional ratios within the same round; take the median across rounds.",
        gate="All three primary cohorts require savings >=0.30 and replay ratio <=1.10 in each natural and pressure batch. Historical and disjoint held-out results reported separately.",
        cpu="One pinned physical CPU per process; four concurrent layout workers at most", memory_limit_B=MEMORY,
        compiler=compiler, flags=FLAGS,
        binary_sha256=binary, input_manifest_sha256=digest(RESULTS/"layout-inputs.json"), source_sha256=sources,
        frozen_plan_sha256=read_json(RESULTS/"layout-inputs.json")["plan_sha256"], checked_cells=len(measures),
        checked_profile_distinct_sum=sum(r["distinct"] for r in mechanisms),
        decision="pass" if all(r["passed"] for r in gates) else "keep-fixed-default",
        coverage=support,cohorts=verification))


def audit(output_dir):
    book = read_json(RESULTS/"layout-inputs.json")
    receipt = read_json(RESULTS/"layout-verification.json")
    assert receipt["input_manifest_sha256"]==digest(RESULTS/"layout-inputs.json")
    rounds = records(RESULTS/"layout-rounds.tsv")
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        for proof in receipt["cohorts"]:
            case=proof["case"]
            work=base/case
            work.mkdir()
            spec={k:v for k,v in book["cases"][case].items() if k!="recipe"}
            save(work/"input.json",spec)
            assert digest(work/"input.json")==proof["input_sha256"]
            save(work/"verified.json",{k:v for k,v in proof.items() if k not in ("case","input_sha256")})
            for b in (0,1):
                rows=[{k:v for k,v in row.items() if k not in ("graph","cohort")} for row in rounds
                      if row["graph"]==spec["graph"] and row["cohort"]==case and int(row["batch"])==b]
                write(work/f"batch-{b}.tsv",rows)
        summarize(output_dir,measurement_root=base,published=receipt)
    expected=("rounds","summary","gate","factorial","paths","support","verification")
    for key in expected:
        filename=f"layout-{key}." + ("json" if key=="verification" else "tsv")
        assert digest(output_dir/filename)==digest(RESULTS/filename), filename


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build","generate","freeze","measure","restore","summary","audit"))
    parser.add_argument("case", choices=CASES, nargs="?")
    parser.add_argument("--cpu", type=int, default=5)
    parser.add_argument("--restored", action="store_true", help="use regenerated, hash-checked public inputs")
    parser.add_argument("--out", type=Path, help="directory for derived tables or verified audit output")
    args = parser.parse_args()
    if args.action not in ("build","summary","audit") and args.case is None:
        parser.error("select a cohort")
    if args.action=="build":
        WORK.mkdir(parents=True,exist_ok=True)
        subprocess.run(["g++", *FLAGS, HERE/"inline_eval.cpp", "-o", WORK/"inline-eval"],check=True)
    elif args.action=="generate":
        fresh_input(args.case,args.cpu)
    elif args.action=="freeze":
        freeze(args.case)
    elif args.action=="restore":
        restore(args.case,args.cpu)
    elif args.action=="measure":
        run_case(args.case,args.cpu,args.restored)
    elif args.action=="audit":
        destination=args.out or WORK/"layout-audit"
        if destination.resolve()==RESULTS.resolve():
            parser.error("select an audit output separate from the published tables")
        audit(destination)
    else:
        summarize(args.out or RESULTS,args.restored)


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
