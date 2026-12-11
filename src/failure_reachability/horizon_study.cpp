
#include "mechanism_input.hpp"
#include "replacement_layout.hpp"
#include "../baselines/failure/subtree.hpp"
#include "../baselines/failure/support_repair.hpp"
#include <iostream>
#include <random>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using namespace fault_baseline;
using Clock = std::chrono::steady_clock;
const std::array<std::string,3> methods{"direct-rank","support-repair","subtree-repair"};
constexpr std::array<int,3> limits{2,4,6};

auto nanoseconds(Clock::duration duration) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(duration).count();
}
long peak_kib() {
    rusage usage{};
    if (getrusage(RUSAGE_SELF,&usage)) throw std::runtime_error("getrusage failed");
    return usage.ru_maxrss;
}

template<class Action>
void isolated(Action action) {
    const pid_t pid=fork();
    if (pid<0) throw std::runtime_error("fork failed");
    if (pid==0) {
        action();
        std::cout.flush();
        _exit(std::cout ? 0 : 1);
    }
    int status=0;
    if (waitpid(pid,&status,0)!=pid || status) throw std::runtime_error("horizon measurement child failed");
}

struct Diagnostics {
    long long prepare=0, dag=0, kernel=0, encode=0, reset=0;
    Count work=0, ball=0, tight=0, affected=0, propagation=0, boundary=0, repair=0;
};

template<bool Measure>
RankRow build(const Graph& g,Node s,int cap,int method,Diagnostics& d) {
    if (method==0) {
        RankBuildStats stats;
        Clock::time_point start;
        if constexpr (Measure) start=Clock::now();
        RankBuilder engine(g);
        if constexpr (Measure) d.prepare=nanoseconds(Clock::now()-start);
        auto row=engine.build<true,false,false,Measure>(s,cap,&stats);
        if constexpr (Measure) {
            d.prepare+=nanoseconds(stats.prepare);
            d.kernel=nanoseconds(stats.propagate);
            d.encode=nanoseconds(stats.sort+stats.encode);
            d.reset=nanoseconds(stats.reset);
            d.work=stats.scans;
        }
        return row;
    }

    std::vector<Node> reached;
    auto table=[&] {
        if (method==1) {
            SupportRepairStats stats;
            auto result=SupportRepair(g,s,cap).build<Measure,Measure>(&reached,&stats);
            if constexpr (Measure) {
                d.prepare=stats.row_init_ns;
                d.dag=stats.dag_ns;
                d.kernel=stats.affected_repair_ns;
                d.ball=stats.ball_edges;
                d.tight=stats.tight_edges;
                d.affected=stats.affected_targets;
                d.propagation=stats.support_scans;
                d.boundary=stats.boundary_scans;
                d.repair=stats.repair_scans;
                d.work=2*d.ball+d.propagation+d.boundary+d.repair;
            }
            return result;
        }
        Clock::time_point start;
        if constexpr (Measure) start=Clock::now();
        SubtreeSSRP engine(g,s,cap);
        if constexpr (Measure) {
            d.prepare=nanoseconds(Clock::now()-start);
            start=Clock::now();
        }
        SubtreeRepairStats stats;
        auto result=engine.build<Measure>(&reached,&stats);
        if constexpr (Measure) {
            d.kernel=nanoseconds(Clock::now()-start);
            d.ball=stats.ball_edges;
            d.affected=stats.candidate_pairs;
            d.boundary=stats.boundary_scans;
            d.repair=stats.repair_scans;
            d.work=d.ball+d.boundary+d.repair;
        }
        return result;
    }();
    Clock::time_point start;
    if constexpr (Measure) start=Clock::now();
    auto result=encode_replacements(g,s,table,reached,cap);
    if constexpr (Measure) d.encode=nanoseconds(Clock::now()-start);
    return result;
}

bool same_record(const Milestones* a,const Milestones* b) {
    return (!a || !b) ? a==b : a->first==b->first && a->size==b->size &&
        std::equal(a->edges.begin(),a->edges.begin()+a->size,b->edges.begin()) &&
        std::equal(a->last.begin(),a->last.begin()+a->size,b->last.begin());
}

struct OracleResult {
    Count checks=0, positives=0, flips=0;
    uint64_t digest=14695981039346656037ULL;
    void add(uint32_t key) {
        for (int i=0; i<4; ++i) {
            digest^=(key>>(8*i))&255;
            digest*=1099511628211ULL;
        }
    }
};

OracleResult check_oracle(const Graph& g,Node s,int cap,const std::vector<RankRow>& rows) {
    std::mt19937 random(512443+s+cap*17);
    Tree witness(g,s,cap);
    const auto& out=g.side[1];
    OracleResult result;
    std::vector<unsigned> seen(g.n);
    std::vector<std::pair<Node,int>> fifo;
    for (unsigned sample=1; sample<=12; ++sample) {
        Edge failed=random()%out.neighbors.size();
        Node t=random()%g.n;
        if (sample%2 && witness.queue.size()>1) {
            t=witness.queue[1+random()%(witness.queue.size()-1)];
            Node v=t;
            for (unsigned up=random()%witness.distance[t]; up; --up) v=witness.parent[v];
            failed=witness.link[v];
        }
        if (sample==12) t=s;

        int distance=cap+1;
        fifo.assign(1,{s,0});
        seen[s]=sample;
        for (size_t i=0; i<fifo.size(); ++i) {
            const auto [u,depth]=fifo[i];
            if (u==t) { distance=depth; break; }
            if (depth==cap) continue;
            for (Edge e=out.offsets[u]; e<out.offsets[u+1]; ++e) {
                Node v=out.neighbors[e];
                if (e==failed || seen[v]==sample) continue;
                seen[v]=sample;
                fifo.emplace_back(v,depth+1);
            }
        }
        for (int k=0; k<=cap; ++k) {
            const bool expected=distance<=k;
            for (const auto& row:rows)
                if (row.allows({s,t,k,0,0,failed})!=expected)
                    throw std::runtime_error("independent deleted-edge BFS mismatch");
            ++result.checks;
            result.positives+=expected;
            result.flips+=!expected && witness.distance[t]>=0 && witness.distance[t]<=k;
            for (uint32_t value:{t,failed,uint32_t(k),uint32_t(expected)}) result.add(value);
        }
    }
    return result;
}

void experiment(const Graph& g,Node source,int cap,size_t ordinal) {
    isolated([&] {
        Diagnostics ignored;
        std::vector<RankRow> rows;
        rows.reserve(methods.size());
        for (int method=0; method<3; ++method)
            rows.push_back(build<false>(g,source,cap,method,ignored));
        for (const auto& row:rows)
            if (row.masks!=rows[0].masks || row.prefix!=rows[0].prefix || row.bytes()!=rows[0].bytes())
                throw std::runtime_error("index directory or bytes mismatch");
        Count reached=0;
        // Match the original source-selection benchmark's record fingerprint.
        uint64_t fingerprint=14695981039346656037ULL;
        auto add=[&](uint32_t value) { fingerprint=(fingerprint^value)*1099511628211ULL; };
        for (Node v=0; v<g.n; ++v) {
            const auto* ref=rows[0].lookup(v);
            if (ref) {
                ++reached;
                add(v); add(ref->first); add(ref->size);
                for (int j=0; j<ref->size; ++j) { add(ref->edges[j]); add(ref->last[j]); }
            }
            for (size_t i=1; i<rows.size(); ++i)
                if (!same_record(ref,rows[i].lookup(v))) throw std::runtime_error("index certificate mismatch");
        }
        const auto oracle=check_oracle(g,source,cap,rows);
        std::cout<<source<<'\t'<<cap<<"\t-2\t0\toracle\t0\t0\t0\t"
                 <<rows[0].bytes()+sizeof(RankRow)+sizeof(Node)<<'\t'<<reached<<'\t'<<fingerprint
                 <<'\t'<<oracle.checks<<'\t'<<oracle.positives<<'\t'<<oracle.flips<<'\t'<<oracle.digest;
        for (int col=0; col<12; ++col) std::cout<<"\t0";
        std::cout<<'\n';
    });
    for (int i=0; i<3; ++i) {
        isolated([&] {
            Diagnostics d;
            const auto start=Clock::now();
            const auto row=build<true>(g,source,cap,i,d);
            const auto time=nanoseconds(Clock::now()-start);
            std::cout<<source<<'\t'<<cap<<"\t-1\t"<<i<<'\t'<<methods[i]<<'\t'<<time<<"\t0\t0\t"
                     <<row.bytes()+sizeof(RankRow)+sizeof(Node)<<"\t0\t0\t0\t0\t0\t0"
                     <<'\t'<<d.prepare<<'\t'<<d.dag<<'\t'<<d.kernel<<'\t'<<d.encode<<'\t'<<d.reset
                     <<'\t'<<d.work<<'\t'<<d.ball<<'\t'<<d.tight<<'\t'<<d.affected
                     <<'\t'<<d.propagation<<'\t'<<d.boundary<<'\t'<<d.repair<<'\n';
        });
    }
    for (int round=0; round<5; ++round) for (int slot=0; slot<3; ++slot) {
        const int method=(ordinal+round+slot)%3;
        isolated([&] {
            const auto rss_before=peak_kib();
            Diagnostics ignored;
            const auto start=Clock::now();
            const auto row=build<false>(g,source,cap,method,ignored);
            const auto time=nanoseconds(Clock::now()-start);
            const auto rss_peak=peak_kib();
            std::cout<<source<<'\t'<<cap<<'\t'<<round<<'\t'<<slot<<'\t'<<methods[method]<<'\t'
                     <<time<<'\t'<<rss_before<<'\t'<<rss_peak<<'\t'<<row.bytes()+sizeof(RankRow)+sizeof(Node);
            for (int col=0; col<18; ++col) std::cout<<"\t0";
            std::cout<<'\n';
        });
    }
}
}

int main(int argc,char** argv) {
    if (argc<5) throw std::invalid_argument("horizon_study {file|layered} N PATH_OR_PATTERN SOURCE...");
    const auto graph=std::string(argv[1])=="layered" ? layered(std::stoul(argv[2]),argv[3])
                                                     : Graph::load(std::stoul(argv[2]),argv[3]);
    std::cout<<"source\tH\tround\torder\tmethod\tbuild_ns\tinitial_rss_KiB\tpeak_rss_KiB\tindex_B\t"
        "reached\trecord_digest\toracle_positions\toracle_positives\toracle_flips\toracle_digest\t"
        "prepare_ns\tdag_ns\tkernel_ns\tencode_ns\treset_ns\twork_scans\tball_edges\ttight_edges\t"
        "affected_pairs\tpropagation_scans\tboundary_scans\trepair_scans\n"<<std::flush;
    for (int arg=4; arg<argc; ++arg) {
        const size_t ordinal=arg-4;
        const Node s=std::stoul(argv[arg]);
        for (size_t h=0; h<limits.size(); ++h)
            experiment(graph,s,limits[(h+ordinal)%limits.size()],ordinal+h);
    }
}
