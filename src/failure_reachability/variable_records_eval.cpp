#include "variable_records.hpp"

#include <atomic>
#include <iostream>
#include <string_view>
#include <type_traits>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using Clock=std::chrono::steady_clock;

int64_t elapsed(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

long peak_kib() {
    rusage usage{};
    if (getrusage(RUSAGE_SELF,&usage)) throw std::runtime_error("cannot read process peak RSS");
    return usage.ru_maxrss;
}

struct Request {
    Query query;
    bool expected;
    size_t slot;
};

struct Workload {
    std::string_view label;
    std::vector<Request> requests;
    size_t fresh_checks=0;
};

size_t locate(const std::vector<Node>& sources,Node root) {
    return std::lower_bound(sources.begin(),sources.end(),root)-sources.begin();
}

Workload load(std::string_view label,const char* path,const std::vector<Node>& sources) {
    std::ifstream file(path);
    std::string header;
    std::getline(file,header);
    if (header!="source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted")
        throw std::runtime_error("unexpected workload header");
    Workload result{label,{}};
    Query q;
    int before,after;
    while (file>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>before>>after) {
        const auto slot=locate(sources,q.s);
        if (slot==sources.size() || sources[slot]!=q.s)
            throw std::runtime_error("unexpected workload source");
        result.requests.push_back({q,after<=q.k,slot});
    }
    if (!file.eof() || result.requests.empty()) throw std::runtime_error("invalid workload");
    return result;
}

// Fresh bounded BFS independently skips the failed CSR edge identity. Sampling
// evenly across the frozen stream keeps oracle work outside the measured loop.
void check_sample(const Graph& graph,Workload& workload) {
    std::vector<uint32_t> seen(graph.n);
    std::vector<Node> queue;
    uint32_t epoch=0;
    const auto& adj=graph.side[1];
    const size_t count=std::min<size_t>(256,workload.requests.size());
    for (size_t sample=0;sample<count;++sample) {
        const auto& request=workload.requests[sample*workload.requests.size()/count];
        const auto& q=request.query;
        if (q.u>=graph.n || q.t>=graph.n || q.failed<adj.offsets[q.u]
            || q.failed>=adj.offsets[q.u+1] || adj.neighbors[q.failed]!=q.v)
            throw std::runtime_error("invalid canonical failed edge");
        ++epoch;
        queue.assign(1,q.s);
        seen[q.s]=epoch;
        size_t start=0,end=1;
        for (int k=0;k<q.k && start<end && seen[q.t]!=epoch;++k) {
            for (;start<end;++start) {
                const Node u=queue[start];
                for (Edge e=adj.offsets[u];e<adj.offsets[u+1];++e) {
                    const Node v=adj.neighbors[e];
                    if (e==q.failed || seen[v]==epoch) continue;
                    seen[v]=epoch;
                    queue.push_back(v);
                }
            }
            end=queue.size();
        }
        if ((seen[q.t]==epoch)!=request.expected)
            throw std::runtime_error("frozen answer disagrees with fresh independent BFS");
    }
    workload.fresh_checks=count;
}

std::vector<RankRow> build_ranks(const Graph& graph,const std::vector<Node>& sources) {
    std::vector<RankRow> result;
    result.reserve(sources.size());
    RankBuilder builder(graph);
    for (auto s : sources) result.push_back(builder.build(s,max_hops));
    return result;
}

std::vector<VariableRecordRow> encode(const std::vector<RankRow>& ranks) {
    std::vector<VariableRecordRow> result;
    result.reserve(ranks.size());
    for (const auto& row : ranks) result.emplace_back(row);
    return result;
}

size_t check_records(const Graph& graph,const std::vector<Node>& sources) {
    const auto ranks=build_ranks(graph,sources);
    const auto candidate=encode(ranks);
    for (size_t s=0;s<sources.size();++s) {
        for (Node v=0;v<graph.n;++v) {
            const auto* expected=ranks[s].lookup(v);
            const auto actual=candidate[s].record(v);
            if (bool(expected)!=(actual.first!=unreachable))
                throw std::runtime_error("changed target membership");
            if (expected && (expected->first!=actual.first || expected->size!=actual.size
                          || expected->edges!=actual.edges || expected->last!=actual.last))
                throw std::runtime_error("changed canonical witness intervals");
        }
    }
    return size_t(graph.n)*sources.size();
}

struct Space {
    size_t directory=0, metadata=0, intervals=0, objects=0;
    size_t total() const { return directory+metadata+intervals+objects; }
};

template<class Row>
Space space(const std::vector<Row>& rows,const std::vector<Node>& sources) {
    Space result;
    result.objects=rows.capacity()*sizeof(Row)+sources.capacity()*sizeof(Node);
    for (const auto& row : rows) {
        if constexpr (std::is_same_v<Row,RankRow>) {
            const auto directory=row.masks.capacity()*sizeof(uint64_t)+row.prefix.capacity()*sizeof(uint32_t);
            result.directory+=directory;
            result.intervals+=row.bytes()-directory;
        } else {
            result.directory+=row.directory_bytes();
            result.metadata+=row.metadata_bytes();
            result.intervals+=row.interval_bytes();
        }
    }
    return result;
}

template<class Row>
void measure_profile(const std::vector<Row>& rows,const std::vector<Node>& sources,const Workload& workload,
                     std::string_view method,int round,int64_t build_ns,int64_t conversion_ns,
                     long build_peak,size_t checked_records) {
    const auto& requests=workload.requests;
    size_t expected=0, scan_records=0, examined_edges=0, matching_edges=0;
    for (const auto& r : requests) {
        const auto& q=r.query;
        auto value=[&] {
            if constexpr (std::is_same_v<Row,RankRow>) {
                const auto* rec=rows[r.slot].lookup(q.t);
                return rec ? *rec : Milestones{};
            } else {
                return rows[r.slot].record(q.t);
            }
        }();
        if (rows[r.slot].allows(q)!=r.expected)
            throw std::runtime_error("layout disagrees with frozen deletion oracle");
        expected+=r.expected;
        if (value.first>q.k || !value.size) continue;
        ++scan_records;
        for (int i=0;i<value.size;++i) {
            ++examined_edges;
            if (value.edges[i]!=q.failed) continue;
            ++matching_edges;
            if (value.last[i]>=q.k) break;
        }
    }

    size_t warm_yes=0, warm_passes=0;
    const auto warm_start=Clock::now();
    do {
        for (const auto& r : requests)
            warm_yes+=rows[locate(sources,r.query.s)].allows(r.query);
        ++warm_passes;
        std::atomic_signal_fence(std::memory_order_seq_cst);
    } while (Clock::now()-warm_start<std::chrono::milliseconds(120));
    if (warm_yes!=expected*warm_passes) throw std::runtime_error("warmup answer mismatch");

    auto replay=[&]<bool Full>() {
        const size_t passes=std::max<size_t>(64,(4'000'000+requests.size()-1)/requests.size());
        size_t totals=0;
        auto start=Clock::now();
        for (size_t pass=0;pass<passes;++pass) {
            for (const auto& r : requests) {
                const auto slot=Full ? locate(sources,r.query.s) : r.slot;
                totals+=rows[slot].allows(r.query);
            }
            std::atomic_signal_fence(std::memory_order_seq_cst);
        }
        const auto duration=elapsed(start);
        if (totals!=expected*passes) throw std::runtime_error("timed replay answer mismatch");
        return double(duration)/(passes*requests.size());
    };

    const double full=replay.template operator()<true>();
    const double located=replay.template operator()<false>();

    // Burst means spread one timing call across 64 or more requests. The
    // reported percentile is a burst percentile, not a single-query tail.
    std::vector<double> bursts;
    size_t burst_yes=0,burst_expected=0;
    for (int pass=0;pass<4;++pass) {
        for (size_t first=0;first+64<=requests.size();) {
            const size_t left=requests.size()-first;
            const size_t count=left<128 ? left : 64;
            const auto start=Clock::now();
            for (size_t i=first;i<first+count;++i) {
                const auto& q=requests[i].query;
                burst_yes+=rows[locate(sources,q.s)].allows(q);
            }
            const auto duration=elapsed(start);
            for (size_t i=first;i<first+count;++i) burst_expected+=requests[i].expected;
            bursts.push_back(double(duration)/count);
            first+=count;
        }
    }
    if (burst_yes!=burst_expected || bursts.empty())
        throw std::runtime_error("burst replay answer mismatch or fewer than 64 requests");
    std::sort(bursts.begin(),bursts.end());
    const double burst_p95=bursts[(95*bursts.size()+99)/100-1];
    const auto bytes=space(rows,sources);
    std::cout<<method<<'\t'<<workload.label<<'\t'<<round<<'\t'<<requests.size()<<'\t'<<expected
             <<'\t'<<full<<'\t'<<located<<'\t'<<burst_p95<<'\t'<<bursts.size()<<'\t'<<bytes.total()
             <<'\t'<<bytes.directory<<'\t'<<bytes.metadata<<'\t'<<bytes.intervals<<'\t'<<bytes.objects
             <<'\t'<<build_ns<<'\t'<<conversion_ns<<'\t'<<build_peak<<'\t'<<peak_kib()
             <<'\t'<<checked_records<<'\t'<<workload.fresh_checks<<'\t'<<scan_records
             <<'\t'<<examined_edges<<'\t'<<matching_edges<<'\n';
}

void trial(const Graph& graph,const std::vector<Node>& sources,const std::array<Workload,2>& workloads,
           bool candidate,int round,size_t checked_records) {
    const auto start=Clock::now();
    auto ranks=build_ranks(graph,sources);
    const auto build_ns=elapsed(start);

    if (!candidate) {
        const auto build_peak=peak_kib();
        for (const auto& workload : workloads)
            measure_profile(ranks,sources,workload,"fixed",round,build_ns,0,build_peak,checked_records);
        return;
    }
    const auto started=Clock::now();
    auto records=encode(ranks);
    const auto conversion_ns=elapsed(started);
    const auto build_peak=peak_kib();
    {
        // Conversion peak includes temporary coexistence, while queries
        // retain only the current child's measured index.
        std::vector<RankRow> retired;
        retired.swap(ranks);
    }
    for (const auto& workload : workloads)
        measure_profile(records,sources,workload,"variable",round,build_ns,conversion_ns,build_peak,checked_records);
}
}

int main(int argc,char** argv) {
    if (argc!=6) throw std::invalid_argument("variable_records_eval N EDGES SOURCES NATURAL FLIP_50");
    const auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream source_file(argv[3]);
    std::vector<Node> sources;
    for (Node s;source_file>>s;) sources.push_back(s);
    std::sort(sources.begin(),sources.end());
    if (sources.empty() || std::adjacent_find(sources.begin(),sources.end())!=sources.end()
        || sources.back()>=graph.n)
        throw std::runtime_error("invalid frozen sources");

    std::array workloads{load("natural",argv[4],sources),load("flip-50",argv[5],sources)};
    for (auto& workload : workloads) check_sample(graph,workload);
    const auto checked_records=check_records(graph,sources);

    std::cout<<"method\tprofile\tround\trequests\tpositive\tfull_ns_per_query\t"
                "located_ns_per_query\tburst_p95_ns_per_query\tbursts\tindex_bytes\t"
                "directory_bytes\tmetadata_bytes\tinterval_bytes\tobjects_bytes\t"
                "rank_build_ns\tconversion_ns\tbuild_peak_kib\twhole_peak_kib\t"
                "target_slots_checked\tfresh_bfs_checks\tscan_records\texamined_edges\tmatching_edges\n";
    std::cout.flush();
    for (int round=0;round<5;++round) {
        for (int step=0;step<2;++step) {
            const auto child=fork();
            if (child<0) throw std::runtime_error("cannot fork a paired trial");
            if (!child) {
                trial(graph,sources,workloads,(round+step)%2!=0,round,checked_records);
                std::cout.flush();
                _exit(0);
            }
            int status=0;
            if (waitpid(child,&status,0)!=child || status)
                throw std::runtime_error("paired trial did not complete");
        }
    }
}
