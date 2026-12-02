"""Verify completed WKRI measurements and write the cross-method frontier input."""
import csv
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from run import OUT, FIELDS, METHODS, digest

COLUMNS = [*FIELDS, "warmup", "timed_batches", "query_threads", "projection_s", "builder"]


def summarize():
    rows = []
    for method in METHODS:
        for path in sorted((OUT/method).glob("*/receipt.json")):
            r = json.loads(path.read_text())
            if any(digest(path.parent/p)!=h for p,h in r["files"].items()):
                raise ValueError(f"{path}: measurement artifact changed")
            row = dict(r["metrics"])
            identity = r["identity"]
            row.update(warmup=identity["warmup"],timed_batches=identity["repeats"],
                       query_threads=identity.get("query_threads",1),
                       builder=row.get("builder", "search" if method=="bibfs" else "scalar"))
            rows.append(row)
    dest = OUT/"main.tsv"
    if dest.exists():
        with dest.open() as f:
            published = {(r["graph"],r["method"]) for r in csv.DictReader(f,delimiter="\t")}
        if published - {(r["graph"],r["method"]) for r in rows}:
            dest = OUT/"runs/partial.tsv"
    dest.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=dest.parent, delete=False) as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader(); w.writerows(rows)
    temporary = Path(f.name)
    temporary.chmod(0o644)
    temporary.replace(dest)
    return rows


if __name__=="__main__":
    print(len(summarize()),"verified measurement receipts")
