#include "sparse_build.hpp"
#include <chrono>
#include <iostream>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using Clock = std::chrono::steady_clock;
constexpr std::array<const char*,3> methods{"direct-cold","direct-reuse","bounded-cold"};

int64_t ns(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

uint64_t record_signature(const RankRow& row) {
    uint64_t value=14695981039346656037ULL;
    auto hash=[&](uint32_t x){ value=(value^x)*1099511628211ULL; };
    for (Node v=0;v<row.nodes;++v) if (const auto* rec=row.lookup(v)) {
        hash(v); hash(rec->first); hash(rec->size);
        for (int i=0;i<rec->size;++i) {hash(rec->edges[i]); hash(rec->last[i]);}
    }
    return value;
}

void batch(const Graph& g,const std::vector<Node>& sources,int cap,
           int round,int order,int method,const char* path) {
    const bool diagnostic=round<0;
    size_t bytes=0;
    int64_t first=0;
    std::vector<uint64_t> signatures;
    const auto start=Clock::now();
    {
        std::optional<RankBuilder> shared;
        if (method==1) shared.emplace(g);
        for (size_t i=0;i<sources.size();++i) {
            Node s=sources[i];
            {
                RankRow row=method==0 ? RankBuilder(g).build(s,cap) :
                            method==1 ? shared->build(s,cap) : build_sparse_rank(g,s,cap);
                bytes+=row.bytes();
                if (diagnostic) signatures.push_back(record_signature(row));
            }
            if (i==0) first=ns(start);
        }
    }
    const int64_t wall=ns(start);
    std::ofstream out(path,std::ios::app);
    out<<round<<'\t'<<order<<'\t'<<methods[method]<<'\t'<<bytes<<'\t'
       <<(diagnostic?0:wall)<<'\t'<<(diagnostic?0:first)<<'\t';
    for (size_t i=0;i<signatures.size();++i) {
        if (i) out<<',';
        out<<signatures[i];
    }
    out<<'\n';
    out.close();
    if (!out) throw std::runtime_error("cannot write batch");
}
}

int main(int argc,char** argv) {
    if (argc<7) return 2;
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    const int cap=std::stoi(argv[3]), rounds=std::stoi(argv[4]);
    const char* path=argv[5];
    std::vector<Node> roots;
    for (int i=6;i<argc;++i) roots.push_back(std::stoul(argv[i]));
    std::ofstream(path)<<"round\torder\tmethod\trow_bytes_sum\twall_ns\tfirst_ns\tsignatures\n";
    for (int round=-1;round<rounds;++round) for (int j=0;j<3;++j) {
        const int method=(round+1+j+roots.front()%3)%3;
        auto child=fork();
        if (child<0) throw std::runtime_error("fork");
        if (!child) {batch(g,roots,cap,round,j,method,path); _exit(0);}
        int status=0;
        if (waitpid(child,&status,0)!=child || status) throw std::runtime_error("batch failed");
    }
}
