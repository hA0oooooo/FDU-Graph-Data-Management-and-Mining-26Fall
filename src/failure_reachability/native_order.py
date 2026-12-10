"""Isolate request-order effects on native Direct-Rank layouts at fixed traffic and input size."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
import random
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from inline_eval import RESULTS, WORK, key, launch, read_json, restored_paths, save, write
from review_eval import FLAGS, HERE, digest, records

COHORTS = ("email-Eu-core-1","soc-Pokec-1")
ORDERS = ("repeated-block","shuffled-blocks")
BASES = (934671,1943639)
TABLES = ("order-rounds.tsv","order-pairs.tsv","order.tsv")


def prepare(group, folder, seed_base):
    restored,nodes,edges,sources,profiles=restored_paths(group)
    warm,pressure=restored/"warm.tsv",profiles["holdout-flip-50"]
    seeds=tuple(seed_base+101*j for j in range(32))
    requests = records(pressure)
    warm_keys = {key(r) for r in records(warm)}
    ids = [key(r) for r in requests]
    if not warm_keys.isdisjoint(ids) or len(ids)!=len(set(ids)):
        raise ValueError("non-unique or non-held-out workload")
    expected = Counter({q:len(seeds) for q in ids})
    blocks = [random.Random(s).sample(requests,k=len(requests)) for s in seeds]
    if len({tuple(map(key,block)) for block in blocks})!=len(seeds):
        raise ValueError("replicated permutation")
    paths = []
    for name, tape in zip(ORDERS,(blocks[0]*len(seeds),sum(blocks,[]))):
        dest = folder/(name+".tsv")
        write(dest,tape)
        if Counter(map(key,records(dest)))!=expected:
            raise ValueError("request-frequency mismatch")
        paths.append(dest)
    if paths[0].stat().st_size!=paths[1].stat().st_size:
        raise ValueError("unequal saved tape size")
    return [str(nodes),edges,sources,warm,*paths], dict(graph=digest(edges),sources=digest(sources),
        warm=digest(warm),held_out=digest(pressure),unique=len(requests),
        tape_sha256={p.name:digest(p) for p in paths},tape_file_bytes=paths[0].stat().st_size)


def run(group,cpu,work,binary,seed_base,expected,inputs_only):
    folder = work/str(seed_base)/group
    folder.mkdir(parents=True)
    args,input_proof=prepare(group,folder,seed_base)
    if input_proof!=expected:
        raise ValueError("regenerated input differs from the measured tape")
    if inputs_only:
        return [],[],[],input_proof
    raw=folder/"timing.tsv"
    launch(cpu,[binary,*args,raw])
    rows=records(raw)
    matrix={(int(r["round"]),r["method"],r["order"]):r for r in rows}
    expect=set(product(range(5),("fixed","native"),ORDERS))
    if (set(matrix)!=expect or len(rows)!=len(expect)
        or len({(r["measured_visits"],r["tape_bytes"],r["tape_rows"],r["warm_visits"]) for r in rows})!=1
        or any(int(r["measured_visits"])<1_000_000 for r in rows)):
        raise ValueError("incomplete or unbalanced timing")
    summaries=[]
    contrasts=[]
    for i in range(5):
        values={(m,o):int(r["elapsed_ns"])/int(r["measured_visits"])
                for (j,m,o),r in matrix.items() if j==i}
        f0,f1=(values["fixed",o] for o in ORDERS)
        n0,n1=(values["native",o] for o in ORDERS)
        contrasts.append(dict(cohort=group,round=i,native_over_fixed_repeated=n0/f0,
            native_over_fixed_shuffled=n1/f1,shuffled_over_repeated_fixed=f1/f0,
            shuffled_over_repeated_native=n1/n0,interaction=(n1/f1)/(n0/f0)))
    for field in list(contrasts[0])[2:]:
        paired=[r[field] for r in contrasts]
        summaries.append(dict(cohort=group,contrast=field,paired_median=median(paired),
            paired_min=min(paired),paired_max=max(paired),above_one=sum(x>1 for x in paired)))
    return [dict(cohort=group,**r) for r in rows],contrasts,summaries,input_proof


def verify_release():
    release=read_json(RESULTS/"order.json")
    for output,sha in release["tables_sha256"].items():
        if digest(RESULTS/output)!=sha:
            raise ValueError(f"changed table {output}")
    with TemporaryDirectory() as tmp:
        target=Path(tmp)
        for seed in BASES:
            batch=release["seed_sets"][str(seed)]
            for name in TABLES:
                rows=[r.copy() for r in records(RESULTS/name) if int(r["seed_base"])==seed]
                for r in rows: del r["seed_base"]
                split=target/name
                write(split,rows)
                original=batch["table_names"][name]
                if digest(split)!=batch["original_tables_sha256"][original]:
                    raise ValueError(f"partition {seed} of {name} does not reproduce original bytes")
            saved=target/"receipt.json"
            save(saved,batch["original_receipt"])
            if digest(saved)!=batch["original_receipt_sha256"]:
                raise ValueError("original receipt reconstruction failed")
    return release


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",choices=("measure","check-inputs","audit"),default="measure")
    p.add_argument("--cpus",nargs=2,type=int)
    p.add_argument("--seed-base",type=int,choices=BASES,help="omit to run both published batches")
    p.add_argument("--work",type=Path,default=WORK/"order-replay",help="fresh scratch directory")
    p.add_argument("--out",type=Path,help="defaults to a results folder within --work")
    args=p.parse_args()
    release=verify_release()
    if args.mode=="audit":
        print("Published tables split byte-for-byte into both measured batches")
        return
    if not args.cpus:
        p.error("--cpus requires two physical core IDs")
    selected=(args.seed_base,) if args.seed_base else BASES
    args.work.mkdir(parents=True)
    out=args.out or args.work/"results"
    if out.resolve()==RESULTS.resolve(): p.error("choose a separate directory for replayed results")
    out.mkdir(parents=True,exist_ok=True)
    binary=args.work/"native-order"
    subprocess.run(["g++",*FLAGS,HERE/"native_order.cpp","-o",binary],check=True)
    report=dict(binary_sha256=digest(binary),published_binary_sha256=release["binary_sha256"],
                compiler=subprocess.check_output(["g++","-dumpfullversion"],text=True).strip(),
                flags=FLAGS,runner_sha256=digest(Path(__file__)),seed_sets={})
    tables={t:[] for t in TABLES}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for seed in selected:
            batch=release["seed_sets"][str(seed)]
            jobs=[pool.submit(run,g,c,args.work,binary,seed,batch["original_receipt"]["cases"][g],
                              args.mode=="check-inputs") for g,c in zip(COHORTS,args.cpus)]
            data=[j.result() for j in jobs]
            report["seed_sets"][str(seed)]={g:r[3] for g,r in zip(COHORTS,data)}
            for pos,name in enumerate(TABLES):
                tables[name].extend(dict(seed_base=seed,**r) for item in data for r in item[pos])
    if args.mode=="measure":
        for n,rows in tables.items(): write(out/n,rows)
        report["tables_sha256"]={n:digest(out/n) for n in TABLES}
    save(out/"order.json",report)


if __name__=="__main__":
    main()
