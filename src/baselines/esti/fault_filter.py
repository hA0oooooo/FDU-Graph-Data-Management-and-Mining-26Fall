"""Build an in-process fault-query prefilter from the pinned ESTI source."""

from pathlib import Path
import subprocess
import tempfile

from build import BUILD, REV, ensure_built

LIBRARY = BUILD/"libesti-fault.so"


def build_library():
    ensure_built()
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        stage = Path(tmp)
        upstream = BUILD/f"ESTI-{REV}"
        source = stage/"ESTI"
        source.mkdir()
        for name in ("ESTI.cpp", "data_structure.h", "query.cpp", "generate_DAG.cpp", "accelerateFELINE.cpp"):
            (source/name).write_text((upstream/"ESTI"/name).read_text())
        common = (upstream/"common.h").read_text()
        common = common[:common.index("// load input graph file")]
        common = common.replace("int edge[maxm], ee[maxn], eb[maxn];", "int *edge, *ee, *eb;")
        common = common.replace("int redge[maxm], ree[maxn], reb[maxn];", "int *redge, *ree, *reb;")
        (stage/"common.h").write_text(common)

        path = source/"data_structure.h"
        header = path.read_text()
        for declaration, replacement in (
            ("bool visited[maxn];","bool* visited;"), ("int stk[maxn];","int* stk;"),
            ("int roots[maxn];","int* roots;"), ("int tmp_in_edges[maxn];","int* tmp_in_edges;"),
            ("int DAG_X[maxn];","int* DAG_X;"), ("int link2root[maxn/32+1];","int* link2root;"),
            ("1<<((x)&31)", "1u<<((x)&31)"), ("1 << ((x) & 31)", "1u << ((x) & 31)"),
        ):
            assert declaration in header, declaration
            header=header.replace(declaration,replacement)
        path.write_text(header)

        original=(source/"ESTI.cpp").read_text()
        prelude=original[:original.index("int main(")]
        index=original[original.index("if (rootN>2*leafN)"):original.index("finish index construction")].rsplit("/*",1)[0]
        adapter=(Path(__file__).with_name("fault_filter.inc")).read_text()
        wrapper=source/"fault.cpp"
        wrapper.write_text(prelude + adapter.replace("/* upstream construction */", index))
        generated=stage/"fault.so"
        subprocess.run(["g++","-std=c++17","-O3","-shared","-fPIC",wrapper,"-o",generated],check=True)
        generated.replace(LIBRARY)
    return LIBRARY


if __name__=="__main__":
    build_library()
