"""Build an in-process fault-query prefilter from the pinned ESTI source."""

import hashlib
from pathlib import Path
import subprocess
import tempfile
from urllib.request import urlretrieve

BUILD = Path(__file__).resolve().parents[3] / "cache/esti"
LIBRARY = BUILD / "libesti-fault.so"
REV = "d893a28de9bf8f407ed24ebefc973f973be1e923"
ARCHIVE_SHA = "02ac5b59e915fdcfde8dd7c30bcce5bcfbf92d4e72ab307aff2786684bf122f3"


def build_library():
    BUILD.mkdir(parents=True, exist_ok=True)
    archive = BUILD / "upstream.tar.gz"
    if not archive.exists():
        partial = BUILD / "upstream.part"
        urlretrieve(f"https://codeload.github.com/YZ-Cai/ESTI/tar.gz/{REV}", partial)
        if hashlib.sha256(partial.read_bytes()).hexdigest() != ARCHIVE_SHA:
            raise ValueError("downloaded ESTI archive hash mismatch")
        partial.replace(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA:
        raise ValueError("cached ESTI archive hash mismatch")
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        stage = Path(tmp)
        subprocess.run(["tar", "-xzf", archive, "-C", stage], check=True)
        upstream = stage / f"ESTI-{REV}"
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
