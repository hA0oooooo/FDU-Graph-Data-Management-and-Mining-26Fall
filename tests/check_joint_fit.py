"""Integration tests for the experimental fit and exact query entry points."""
import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class JointFit(unittest.TestCase):
    def test_exact_answers_and_budgets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            nodes=14
            edges=[(u,(u+1)%nodes) for u in range(nodes)]
            edges += [(u,v) for u in (0,4,8) for v in range(2,13) if v!=u]
            distance=[[100]*nodes for _ in range(nodes)]
            for v in range(nodes):
                distance[v][v]=0
            for u,v in edges:
                distance[u][v]=1
            for p in range(nodes):
                for u in range(nodes):
                    for v in range(nodes):
                        distance[u][v]=min(distance[u][v],distance[u][p]+distance[p][v])
            (root/"graph.edges").write_text("".join(f"{u}\t{v}\n" for u,v in edges))
            for name,sources in (("train",range(5)),("validation",range(5,9)),
                                 ("benchmark",range(9,nodes))):
                (root/f"{name}.tsv").write_text("s\tt\tk\td\n"+"".join(
                    f"{s}\t{t}\t{k}\t{distance[s][t]}\n"
                    for s in sources for t in range(nodes) for k in (0,2,4,6)))
            env=dict(os.environ,KHOP_CANONICAL_EDGES="1",KHOP_QUERY_REPEATS="5")
            for method in ("adaptive-demand","wide-static","wide-fixed","wide-joint"):
                for work in (0,1200,2**64-1):
                    with self.subTest(method=method,work=work):
                        dest=root/f"{method}-{work}"
                        graph=[method,str(nodes),root/"graph.edges"]
                        subprocess.run([BINARY,"joint-fit",*graph,root,dest,str(work),"320"],
                                       env=env,check=True)
                        with (dest/"fit.tsv").open() as file:
                            fitted=next(csv.DictReader(file,delimiter="\t"))
                        self.assertLessEqual(int(fitted["work_scans"]),work)
                        self.assertLessEqual(int(fitted["index_bytes"]),320)
                        if not work:
                            self.assertEqual(fitted["index_bytes"],"0")
                        query=dest/"query"
                        subprocess.run([BINARY,"measure-eval",*graph,root/"benchmark.tsv",
                                        query,dest/"radii.tsv","320"],env=env,check=True)
                        self.assertEqual((dest/"table.bin").read_bytes(),(query/"table.bin").read_bytes())


if __name__=="__main__":
    BINARY=Path(sys.argv.pop(1)).resolve()
    unittest.main()
