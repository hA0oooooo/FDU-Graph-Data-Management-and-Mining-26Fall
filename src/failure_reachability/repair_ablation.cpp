#include "../baselines/failure/fused_repair.hpp"
#include "mechanism_input.hpp"
#include <bit>
#include <iostream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using Clock=std::chrono::steady_clock;
constexpr std::array methods{"original","two-pass","fused","skip-terminal","direct-output",
                             "full","change","change-skip-empty"};

template<bool Diagnose>
void run(const Graph& g,Node source,int method,int round) {
    RankBuildStats rank;
    fault_baseline::SupportRepairStats repair;
    std::vector<RankRow> rows;
    rows.reserve(1);
    auto start=Clock::now();
    if (!method) {
        std::vector<Node> reached;
        auto table=fault_baseline::SupportRepair(g,source).build<Diagnose>(&reached,&repair);
        rows.push_back(encode_replacements(g,source,table,reached));
    } else if (method<5) {
        FusedRepair solver(g);
        rows.push_back(solver.build(source,max_hops,method-1,Diagnose ? &repair : nullptr));
    } else {
        RankBuilder solver(g);
        if (method==5) rows.push_back(solver.build<false,false,false,Diagnose>(source,max_hops,&rank));
        if (method==6) rows.push_back(solver.build<true,false,false,Diagnose>(source,max_hops,&rank));
        if (method==7) rows.push_back(solver.build<true,false,true,Diagnose>(source,max_hops,&rank));
    }
    auto elapsed=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
    rusage usage{};
    getrusage(RUSAGE_SELF,&usage);
    const auto& row=rows.front();
    std::cout<<source<<'\t'<<round<<'\t'<<methods[method]<<'\t'<<elapsed<<'\t'
             <<usage.ru_maxrss<<'\t'<<row.bytes()<<'\t'<<canonical(rows);
    if constexpr (Diagnose) {
        Count active=0,scans=0,boundary=0,terminal=0,pairs=0,reached=0;
        for (Node v=0;v<g.n;++v) {
            const auto* m=row.lookup(v);
            if (!m) continue;
            ++reached;
            unsigned layers=0;
            for (int i=0;i<m->size;++i)
                if (m->last[i]+1<max_hops) layers|=1u<<m->last[i];
            Count a=(m->first<max_hops)+std::popcount(layers);
            active+=a;
            scans+=a*g.side[1].degree(v);
            Count cost=Count(m->size)*g.side[0].degree(v);
            boundary+=cost;
            if (m->first==max_hops) terminal+=cost;
            pairs+=m->size;
        }
        if (method<5 && (repair.boundary_scans!=boundary-(method>=3 ? terminal : 0)
                          || repair.affected_targets!=pairs)) throw std::logic_error("repair work");
        if (method>=6 && (rank.active!=active || rank.scans!=scans)) throw std::logic_error("change work");
        std::cout<<'\t'<<reached<<'\t'<<repair.ball_edges<<'\t'<<repair.tight_edges<<'\t'
                 <<repair.affected_targets<<'\t'<<repair.support_scans<<'\t'<<repair.boundary_scans
                 <<'\t'<<repair.repair_scans<<'\t'<<rank.active<<'\t'<<rank.scans<<'\t'<<rank.merges;
    }
    std::cout<<std::endl;
}
}

int main(int argc,char** argv) {
    if (argc<5) throw std::invalid_argument("repair_ablation file|layered N PATH_OR_PATTERN SOURCE...");
    const auto graph=std::string(argv[1])=="layered" ? layered(std::stoul(argv[2]),argv[3]) :
                                                       Graph::load(std::stoul(argv[2]),argv[3]);
    std::cout<<"source\tround\tmethod\tbuild_ns\tpeak_kib\tindex_bytes\tdigest\treached\tball_edges\t"
               "tight_edges\taffected_targets\tsupport_scans\tboundary_scans\trepair_scans\tactive\tscans\tmerges"<<std::endl;
    for (int arg=4;arg<argc;++arg) {
        const Node source=std::stoul(argv[arg]);
        for (int round=-1;round<5;++round) {
            for (size_t i=0;i<methods.size();++i) {
                int method=(i+round+1+arg-4)%methods.size();
                pid_t pid=fork();
                if (pid<0) throw std::runtime_error("fork failed");
                if (!pid) {
                    if (round<0) run<true>(graph,source,method,round);
                    else run<false>(graph,source,method,round);
                    _exit(0);
                }
                int status=0;
                if (waitpid(pid,&status,0)!=pid || status) return 1;
            }
        }
    }
}
