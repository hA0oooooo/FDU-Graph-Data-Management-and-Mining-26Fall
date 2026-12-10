#include "mechanism_input.hpp"
#include "replacement_layout.hpp"
#include "../baselines/failure/subtree.hpp"
#include "../baselines/failure/support_repair.hpp"
#include <filesystem>
#include <iostream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using namespace fault_baseline;
using Clock = std::chrono::steady_clock;
long long ns(Clock::duration dt) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(dt).count();
}

const std::array<std::string,5> methods{
    "direct-rank","subtree-repair","support-repair","ssrp-separator","dso-near-tail"
};

template<bool Diagnose>
void measure(const Graph& graph, Node source, int method, int round, const std::string& path) {
    SupportRepairStats stats{};
    RankBuildStats rank_stats{};
    std::vector<Node> reached;
    std::vector<RankRow> rows;
    rows.reserve(1);
    long long encode_ns=0;
    const auto start=Clock::now();
    if (method==0) {
        RankBuilder builder(graph);
        rows.push_back(builder.build<true,false,false,Diagnose>(source,max_hops,&rank_stats));
        if constexpr (Diagnose) encode_ns=ns(rank_stats.encode)+ns(rank_stats.sort);
    } else {
        auto table=[&] {
            switch (method) {
                case 1: return SubtreeSSRP(graph,source).build(&reached);
                case 2: return SupportRepair(graph,source).template build<Diagnose>(&reached,&stats);
                case 3: return ShortSeparatorSSRP(graph,source).build(&reached);
                default: return NearTailDSO(graph,source).build(&reached);
            }
        }();
        const auto encoded=Clock::now();
        rows.push_back(encode_replacements(graph,source,table,reached));
        encode_ns=ns(Clock::now()-encoded);
    }
    auto elapsed=ns(Clock::now()-start);
    rusage usage{};
    getrusage(RUSAGE_SELF,&usage);
    const auto fingerprint=Diagnose ? canonical(rows) : 0;
    std::ofstream out(path,std::ios::app);
    out<<source<<'\t'<<round<<'\t'<<methods[method]<<'\t'<<elapsed<<'\t'<<encode_ns<<'\t'
       <<usage.ru_maxrss<<'\t'<<rows[0].bytes()<<'\t'<<fingerprint<<'\t'
       <<(method==0?rank_stats.reached:reached.size())<<'\t'<<rank_stats.scans<<'\t'
       <<stats.ball_edges<<'\t'<<stats.tight_edges<<'\t'<<stats.affected_targets<<'\t'
       <<stats.support_scans<<'\t'<<stats.boundary_scans<<'\t'<<stats.repair_scans<<'\t'
       <<stats.support_resets<<'\t'<<stats.processed_faults<<'\n';
    out.close();
    if (!out) throw std::runtime_error("could not persist timing");
}
}

int main(int argc,char** argv) {
    if (argc<6) throw std::invalid_argument("mechanism {file|layered} N PATH_OR_PATTERN OUTPUT SOURCE...");
    const auto graph=std::string(argv[1])=="layered" ? layered(std::stoul(argv[2]),argv[3]) :
                                                       Graph::load(std::stoul(argv[2]),argv[3]);
    if (std::filesystem::exists(argv[4])) throw std::invalid_argument("output exists");
    std::ofstream(argv[4])<<"source\tround\tmethod\tbuild_ns\tencode_ns\tpeak_kib\tindex_bytes\tdigest\t"
        "reached\tdirect_scans\tball_edges\ttight_edges\taffected_targets\tsupport_scans\t"
        "boundary_scans\trepair_scans\tsupport_resets\tprocessed_faults\n";
    for (int arg=5; arg<argc; ++arg) {
        Node source=std::stoul(argv[arg]);
        for (int round=-1; round<5; ++round) {
            for (int slot=0; slot<5; ++slot) {
                int method=(slot+round+1+arg-5)%5;
                const pid_t child=fork();
                if (child<0) throw std::runtime_error("fork failed");
                if (child==0) {
                    if (round<0) measure<true>(graph,source,method,round,argv[4]);
                    else measure<false>(graph,source,method,round,argv[4]);
                    _exit(0);
                }
                int status=0;
                if (waitpid(child,&status,0)!=child || status) {
                    std::cerr<<"failed source "<<source<<", method "<<methods[method]<<", round "<<round<<'\n';
                    return 1;
                }
            }
        }
    }
}
