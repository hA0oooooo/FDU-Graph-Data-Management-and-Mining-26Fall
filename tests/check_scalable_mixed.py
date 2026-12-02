"""Check interleaved Scalable K-Reach routing and each resident allocation against independent fixed indices."""
from collections import deque
import json
import os
from pathlib import Path
from random import Random
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "src/baselines/scalable"
sys.path.insert(0, str(HERE))
from mixed import executable


def distances(n, edges):
    adjacency = [[] for _ in range(n)]
    for u, v in edges:
        adjacency[u].append(v)
    rows = []
    for s in range(n):
        dist = [-1]*n
        dist[s] = 0
        queue = deque([s])
        while queue:
            u = queue.popleft()
            for v in adjacency[u]:
                if dist[v] == -1:
                    dist[v] = dist[u]+1
                    queue.append(v)
        for t,d in enumerate(dist):
            rows.extend((s,t,k,d) for k in (2,4,6))
    return rows


def main():
    rng = Random(8271)
    graph_sets = [(10, [(i,i+1) for i in range(9)]),
                  (11, [(1,0),(0,2),(1,3),(3,4),(4,2),(5,2),(1,6),(1,7),(0,8),(0,9),(0,10)]),
                  (8, [(0,1),(1,1),(1,2),(1,2),(2,0),(2,3),(3,1),(4,5),(4,7)])]
    for n in (5,9,16,25):
        graph_sets.append((n, [(s,t) for s in range(n) for t in range(n) if rng.randrange(10)<2]))
    mixed,_ = executable()
    checks = 0
    with TemporaryDirectory() as tmp:
        p=Path(tmp)
        fixed=p/"fixed"
        subprocess.run(["g++","-std=c++17","-O3",HERE/"scalable.cpp","-o",fixed],check=True)
        def run(binary,n,mode,b,cap):
            out=subprocess.check_output([binary,str(n),p/"edges",p/"queries",mode,str(b),str(cap),p/"answers"],
                                        env=dict(os.environ,KHOP_QUERY_REPEATS="1"),text=True)
            return json.loads(out),(p/"answers").read_text().splitlines()
        for n,edges in graph_sets:
            queries=distances(n,edges)
            rng.shuffle(queries)
            (p/"edges").write_text("".join(f"{s} {t}\n" for s,t in edges))
            (p/"queries").write_text("s t k d\n"+"".join(" ".join(map(str,q))+"\n" for q in queries))
            for b,cap in ((0,0),(1,2),(3,4)):
                meta,answers=run(mixed,n,"mixed",b,cap)
                expected=[str(int(0<=d<=k)) for _,_,k,d in queries]
                assert answers==expected
                sizes=[]
                for k in (2,4,6):
                    reference,subset=run(fixed,n,str(k),b,cap)
                    assert subset==[ans for (_,_,threshold,_),ans in zip(queries,answers) if threshold==k]
                    sizes.append(reference["index_allocated_bytes"])
                assert meta["threshold_bytes"]==sizes and meta["index_allocated_bytes"]==sum(sizes)
                checks+=len(answers)
    print(f"{len(graph_sets)} graphs, 3 hub configurations, {checks} mixed answers and 63 allocations verified")


if __name__=="__main__":
    main()
