"""Paired depth timing audit and exact offline analysis of frozen per-query traces."""
import argparse
import csv
import io
import json
from collections import Counter, defaultdict, namedtuple
from bisect import bisect_left
from itertools import accumulate
from pathlib import Path
from statistics import geometric_mean as geo, median, mean
from adaptive_run import OUT, WORK, load, digest, records
from adaptive_depth import verify as verify_depth

TRACES = WORK.parent / "layer/traces"
TABLE = OUT / "layer-diagnosis.tsv"
REPORT = TABLE.with_suffix(".json")
PROFILES = ("sample", "paired", "shared", "drift")
DEPTHS = range(7)
MODE = ("front", "all", "survived", "root", "boundary", "tight")
Row = namedtuple("Row", "k work next scans probes fallback root boundary tight blocked front_scans")


def check(test, reason):
    if not test:
        raise ValueError(reason)


def timing():
    check(load(OUT / "inference.json")["passed"] is False, "original joint test")
    costs = defaultdict(dict)
    for x in records(OUT / "depth.tsv"):
        r = int(x["round"])
        if r >= 0:
            k = x["graph"], x["split"], int(x["source"])
            costs[k].setdefault(x["method"], {})[r] = int(x["build_ns"]) + int(x["first_ns"])
    check(len(costs) == 112, "depth coverage")
    choices = {}
    pairs, oracles = [], []
    for g in sorted({g for g, _, _ in costs}):
        a = [v for (graph, split, _), v in costs.items() if graph == g and split == "validation"]
        b = [v for (graph, split, _), v in costs.items() if graph == g and split == "new"]
        check((len(a), len(b)) == (4, 8), g)
        fixed = [f"fix{d}-0" for d in DEPTHS]
        m = min(fixed, key=lambda f: geo(median(v[f].values()) for v in a))
        rel = []
        for v in b:
            rel.append(median(v[m][i] / v["front-0"][i] for i in range(5)))
            f = min(fixed, key=lambda t: median(v[t][i] for i in range(3)))
            oracles.append(median(v[m][i] / v[f][i] for i in (3, 4)))
        choices[g] = dict(depth=int(m[3]), ratio=round(geo(rel), 6), wins=sum(x > 1 for x in rel))
        pairs += rel
    check(sum(x > 1 for x in pairs) == 8 and round(geo(pairs), 3) == 0.826, "historical decision")
    return dict(graphs=choices, wins=8, ratio=round(geo(pairs), 6),
                oracle=round(geo(oracles), 6), median=round(median(oracles), 6),
                over_ten=sum(x > 1.10 for x in oracles))


def frozen():
    source_layer = {}
    for groups in [load(OUT.parent / "threshold/sources.json"), load(OUT / "inputs.json")["graphs"]]:
        for g, meta in groups.items():
            for x in meta["selected"]:
                key = g, x["source"]
                check(key not in source_layer, "overlap")
                source_layer[key] = x["layer"]
    refs = {}
    for phase in ("development", "confirmation"):
        for x in records(OUT / f"{phase}.tsv"):
            if x["round"] == "-1" and x["method"] == "front-0" and x["profile"] in PROFILES:
                g, s = x["graph"], int(x["source"])
                key = g, x["split"], s, x["profile"]
                refs[key] = (source_layer[g, s], int(x["n"]), int(x["work"]), int(x["paid"]))
    check(len(refs) == 274, "frozen streams")
    return refs


def read_traces(path):
    groups = defaultdict(lambda: defaultdict(dict))
    with path.open() as f:
        for x in csv.DictReader(f, delimiter="\t"):
            key = x["graph"], x["split"], int(x["source"]), x["profile"]
            i, h = int(x["i"]), int(x["h"])
            check(i not in groups[key][h], "duplicate query")
            groups[key][h][i] = Row(*(int(x[k]) for k in Row._fields))
    for key, src in groups.items():
        check(set(src)==set(DEPTHS),key)
        layers = []
        for h in sorted(src):
            a = [src[h][j] for j in range(1, len(src[h]) + 1)]
            work = a[0].work
            check(work <= 65536 and all((x.work,x.next)==(work,a[0].next) for x in a), key)
            if layers:
                prior = layers[-1]
                check(len(prior)==len(a) and all(x.k == y.k for x,y in zip(prior,a)),key)
                if work == prior[0].work:
                    check(all(x.scans == y.scans for x,y in zip(prior,a)), key)
                    continue
                check(work == prior[0].work + prior[0].next, key)
            check(h == len(layers), key)
            layers.append(a)
        yield key, layers


def trajectory(layers, rule, factor=1, immediate=False, initial=0):
    # The root is undecided after common filters iff the positive-cap probe scans an arc.
    credit = actual = ref = 0
    last = len(layers)-1
    h = min(initial,last)
    promotion = [0]*h
    for i in range(len(layers[0])):
        if rule != "front" and not immediate and h < last and layers[h][i].scans and credit >= factor * layers[h][i].next:
            promotion.append(i)
            h += 1
            credit = 0
        x = layers[h][i]
        ref += x.scans
        if rule == "front":
            actual += x.front_scans
            while h < last and layers[h+1][i].work * 4 <= actual:
                promotion.append(i+1)
                h += 1
        else:
            actual += x.scans
            if rule == "all":
                credit += x.scans
            elif rule == "survived":
                credit += x.scans - x.fallback * x.probes
            else:
                credit += getattr(x, rule)
            if immediate and h < last and credit >= factor * x.next:
                promotion.append(i+1)
                credit = 0
                h += 1
    return promotion, actual, ref, credit


def inspect(key, layers, meta, fixed, coverage, windows):
    g, split, s, profile = key
    degree, n, prior_work, prior_paid = meta
    check(n == len(layers[0]) and layers[0][0].work == 0, key)
    last = len(layers)-1
    costs = [list(accumulate((x.scans for x in a), initial=a[0].work)) for a in layers]
    expected = [sum(c[min(n,t)] for t in (4,16,64,256)) for c in costs]
    ends = [c[-1] for c in costs]
    gd = min(last, fixed)
    z = dict(graph=g, split=split, source=s, profile=profile, degree=degree, n=n,
             fixed_scans=",".join(map(str,ends)), mixed_scans_x4=",".join(map(str,expected)),
             work=",".join(str(a[0].work) for a in layers),
             tight_by_h=",".join(str(sum(x.tight for x in a)) for a in layers[:-1]),
             overall_credit=sum(x.tight for a in layers[:-1] for x in a),
             total_delta=ends[0]-ends[-1]+layers[-1][0].work,
             limit=int(last<6 and layers[-1][0].next>0),
             feasible=last, fixed=gd, fixed_cost=ends[gd], optimum=ends.index(min(ends)), best=min(ends),
             mixed4=expected[gd], best4=min(expected),
             known4=sum(min(c[min(n,t)] for c in costs) for t in (4,16,64,256)))
    for h in range(last):
        for x,y in zip(layers[h],layers[h+1]):
            delta = x.scans - y.scans
            check(0 <= x.root <= x.boundary <= x.tight <= delta, (key, h, x, y))
            row = coverage[split,profile,degree,h,x.k]
            row["n"] += 1
            row["scans"] += x.scans
            row["delta"] += delta
            row["blocked"] += x.blocked
            row["direct"] += int(x.scans == 0 and not x.blocked)
            row["fallbacks"] += x.fallback
            row["backup"] += x.scans - x.probes
            row["abandoned"] += x.probes * x.fallback
            row["lost_on_abort"] += (delta-x.tight)*x.fallback
            row["root"] += x.root
            row["boundary"] += x.boundary
            row["tight"] += x.tight
    for rule in MODE:
        for factor in ([4] if rule=="front" else [1,4]):
            buys, actual, ref, credit = trajectory(layers,rule,factor)
            h = len(buys)
            work = layers[h][0].work
            if rule == "front":
                check((work,actual)==(prior_work,prior_paid), (key,work,actual,prior_work,prior_paid))
            else:
                check(work * factor <= actual, "overspend")
            selection = ends[h]-min(ends)
            delay = ref + work - ends[h]
            by_layer = sum(costs[j][p]-costs[j+1][p]+layers[j][0].next for j,p in enumerate(buys))
            check(delay == by_layer >= 0 and selection + delay == ref+work-min(ends), key)
            label = rule if rule=="front" else rule+str(factor)
            z[label+"_depth"] = h
            z[label+"_buys"] = ",".join(map(str,buys))
            z[label+"_selection"] = selection
            z[label+"_delay"] = delay
            z[label+"_first"] = buys[0] if buys else -1
            if rule=="front":
                z["variable_delta"] = actual-ref
            if rule != "front":
                eager = trajectory(layers,rule,factor,True)[0]
                z[label+"_tail"] = int(bool(eager and eager[-1]==n))
                z[label+"_no_signal"] = int(not buys and credit==0 and last>0)
                z[label+"_pending"] = int(h<last and credit>=factor*layers[h][0].next)
                assess(windows, split, profile, label, costs, buys, n)
    for label in ("p411","p412","p012","p112","p212","p312","p412i"):
        rule = MODE[int(label[1])+1]
        factor, initial = int(label[2]), int(label[3])
        buys, _, ref, _ = trajectory(layers, rule, factor, label.endswith("i"), initial)
        d = len(buys)
        z[label+"_buys"] = ",".join(map(str,buys))
        z[label+"_selection"] = ends[d]-min(ends)
        z[label+"_delay"] = ref+layers[d][0].work-ends[d]
        check(z[label+"_delay"]==sum(costs[j][p]-costs[j+1][p]+layers[j][0].next for j,p in enumerate(buys)),key)
    return z


def assess(windows, split, profile, label, costs, buys, n):
    # p completed queries, h is the depth before a possible expansion at p.
    points = {0,4,16,64,128,*buys}
    for w in (16,64,0):
        count = Counter()
        for p in sorted(points):
            h = bisect_left(buys,p)
            if p+w>n or h+1==len(costs):
                continue
            u = p+w if w else n
            a,b = costs[h],costs[h+1]
            gain = a[u]-a[p] - (b[u]-b[p]) - (b[0]-a[0])
            trigger = p in buys
            count["positions"] += 1
            count["triggers"] += int(trigger)
            count["profitable"] += int(gain>0)
            count["hits"] += int(gain>0 and trigger)
            count["missed"] += max(0,gain) if not trigger else 0
            count["wasted"] += max(0,-gain) if trigger else 0
        if count:
            row = windows[split,profile,label,w]
            row["streams"] += 1
            row.update(count)
            for name,den in (("precision","triggers"),("recall","profitable")):
                if count[den]:
                    row[name+"_sum"] += count["hits"]/count[den]
                    row[name+"_sources"] += 1


def unpack(archive):
    return [dict(zip(archive["fields"], row, strict=True)) for row in archive["rows"]]


def packed(data, labels):
    keys = sorted({k for row in data.values() for k in row})
    return dict(fields=labels.split()+keys, rows=[[*k,*[round(data[k][x],8) for x in keys]] for k in sorted(data)])


def collect():
    refs = frozen()
    scores = timing()
    coverage, windows = defaultdict(Counter), defaultdict(Counter)
    rows = {}
    protocol = load(TRACES.parent/"diagnose.json")
    check(len(protocol["files"]) == 112, "trace count")
    for name, sha in sorted(protocol["files"].items()):
        path = TRACES/name
        check(digest(path)==sha, name)
        for key, layers in read_traces(path):
            check(key not in rows, "duplicate stream")
            rows[key] = inspect(key,layers,refs[key],scores["graphs"][key[0]]["depth"],coverage,windows)
    check(set(rows)==set(refs),"missing streams")
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=next(iter(rows.values())).keys(), delimiter="\t",lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows[k] for k in sorted(rows))
    TABLE.write_text(out.getvalue())
    meta = dict(timing=scores, table=digest(TABLE), protocol=protocol,
                source=digest(Path(__file__)),
                credits=packed(coverage,"split profile degree h k"),
                windows=packed(windows,"split profile rule window"))
    REPORT.write_text(json.dumps(meta, ensure_ascii=False,separators=(",",":"))+"\n")


def compare_online(path):
    # First paid prefix is stored as the number of requests completed before expansion.
    counts = Counter()
    states = {(x["graph"],x["source"],x["profile"]): x for x in records(TABLE)}
    for row in records(path):
        x = states.get((row["graph"],row["source"],row["profile"]))
        if x is None:
            continue
        m = row["method"]
        if m+"_buys" in x:
            label = m
        elif m in ("p310","p340","p410","p440","p010","p110","p210"):
            label = MODE[int(m[1])+1]+m[2]
        else:
            continue
        seq = x[label+"_buys"]
        n = int(row["n"])
        buys = list(map(int,seq.split(","))) if seq else []
        h = sum(t<=n if label=="front" or label.endswith("i") else t<n for t in buys)
        expected = int(x["work"].split(",")[h])
        check(int(row["work"])==expected, (row["graph"],row["source"],m,n,expected,row["work"]))
        counts[m] += 1
    check(counts, "no comparable arms")
    print("online build work matches",sum(counts.values()),dict(counts))


def verify():
    refs = frozen()
    meta = load(REPORT)
    check(meta["table"]==digest(TABLE) and timing()==meta["timing"], "archived results")
    check(meta["source"]==digest(Path(__file__)), "analysis script differs")
    rows = []
    seen = set()
    for r in records(TABLE):
        x = {k:v if k in ("graph","split","profile","degree","fixed_scans","mixed_scans_x4","work","tight_by_h") or k.endswith("_buys") else int(v) for k,v in r.items()}
        k = x["graph"],x["split"],x["source"],x["profile"]
        check(k not in seen and refs[k][:2]==(x["degree"],x["n"]),k)
        seen.add(k)
        check(0<=x["best"]<=x["fixed_cost"] and 0<=x["known4"]<=x["best4"]<=x["mixed4"],k)
        end = list(map(int,x["fixed_scans"].split(",")))
        mix = list(map(int,x["mixed_scans_x4"].split(",")))
        work = list(map(int,x["work"].split(",")))
        check(len(end)==len(mix)==len(work)==x["feasible"]+1 and work==sorted(set(work)),k)
        check(x["best"]==min(end) and x["best4"]==min(mix) and end[x["fixed"]]==x["fixed_cost"], k)
        check(x["total_delta"]==end[0]-end[-1]+work[-1] and 0<=x["overall_credit"]<=x["total_delta"],k)
        check(sum(int(a) for a in x["tight_by_h"].split(",") if a)==x["overall_credit"],k)
        for rule in MODE:
            for f in ([""] if rule=="front" else ["1","4"]):
                z=rule+f
                check(0<=x[z+"_depth"]<=x["feasible"] and (x[z+"_depth"]==0)==(x[z+"_first"]<0),k)
                check(x[z+"_delay"]>=0 and x[z+"_selection"]==end[x[z+"_depth"]]-min(end),k)
                buys = x[z+"_buys"]
                check((len(buys.split(",")) if buys else 0)==x[z+"_depth"],k)
        check(x["best"]+x["front_selection"]+x["front_delay"]+x["variable_delta"]==sum(refs[k][2:]),k)
        rows.append(x)
    check(seen==set(refs),"stream coverage")
    credits=unpack(meta["credits"])
    checks = 0
    for x in credits:
        check(0<=x["root"]<=x["boundary"]<=x["tight"]<=x["delta"]<=x["scans"], "credit monotonicity")
        checks+=x["n"]
    check(checks==sum(x["n"]*x["feasible"] for x in rows),"adjacent checks")
    for a,b in (("tight","overall_credit"),("delta","total_delta")):
        check(sum(row[a] for row in credits)==sum(row[b] for row in rows),"credit totals")
    for x in unpack(meta["windows"]):
        check(0<=x["hits"]<=min(x["triggers"],x["profitable"])<=x["positions"],"checkpoint accounting")
        for m in ("precision","recall"):
            check(0<=x[m+"_sum"]<=x[m+"_sources"]<=x["streams"],"source weighting")
    print("paired adjacent checks",checks,"streams",len(rows))
    for p in PROFILES:
        panel=[x for x in rows if x["split"]=="new" and x["profile"]==p]
        print(p,len(panel),{k:sum(x[k] for x in panel) for k in ("fixed_cost","best","mixed4","best4","known4")})
        for label in ("front","all1","survived1","root1","boundary1","tight1","tight4"):
            print(label,*(sum(x[label+"_"+col] for x in panel) for col in ("selection","delay")),
                  "never grew",sum(x[label+"_depth"]==0 for x in panel))
    print("A0",meta["timing"]["wins"],meta["timing"]["ratio"])


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("audit","collect","verify"))
    parser.add_argument("--online",type=Path,nargs="+",default=[])
    args=parser.parse_args()
    action=args.action
    verify_depth()
    if action=="audit":
        print(timing())
    else:
        if action=="collect":
            collect()
        verify()
        for path in args.online:
            compare_online(path)

