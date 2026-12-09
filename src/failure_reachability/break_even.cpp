#include "rank.hpp"
#include "../baselines/failure/replacement.hpp"
#if __has_include("../baselines/failure/subtree.hpp")
#include "../baselines/failure/subtree.hpp"
#define HAS_SUBTREE_SSRP 1
#endif
#include <chrono>
#include <filesystem>
#include <iostream>
#include <memory>
#include <string_view>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

extern "C" size_t esti_fault_build(uint32_t nodes,uint32_t edges,
                                  const uint32_t* offsets_out,const uint32_t* neighbors_out,
                                  const uint32_t* offsets_in,const uint32_t* neighbors_in);
extern "C" bool esti_fault_may_reach(int s,int t,int k);
extern "C" size_t esti_fault_workspace();

namespace {
using namespace failure_reach;
using Clock = std::chrono::steady_clock;
using Time = int64_t;
using fault_baseline::ReplacementTable;
constexpr uint64_t no_key = std::numeric_limits<uint64_t>::max();

Time elapsed(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

uint64_t fault_key(const Query& q) {
    return uint64_t(q.s)<<32 | q.failed;
}

struct Request {
    Query q;
    int original, deleted;
    bool yes() const { return deleted<=q.k; }
};
using Requests = std::vector<Request>;

Requests load_requests(const char* path,const Graph& g,const std::vector<Node>& sources) {
    std::ifstream input(path);
    std::string header;
    std::getline(input,header);
    if (header!="source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted")
        throw std::runtime_error("invalid workload header");
    Requests requests;
    Request row;
    auto& q = row.q;
    const auto& out = g.side[1];
    while (input>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>row.original>>row.deleted) {
        if (!std::binary_search(sources.begin(),sources.end(),q.s) || q.t>=g.n ||
            q.k<0 || q.k>max_hops || q.u>=g.n || q.v>=g.n ||
            q.failed<out.offsets[q.u] || q.failed>=out.offsets[q.u+1] ||
            out.neighbors[q.failed]!=q.v || row.original>row.deleted)
            throw std::runtime_error("query outside frozen graph contract");
        requests.push_back(row);
    }
    if (!input.eof() || requests.empty()) throw std::runtime_error("empty or invalid workload");
    return requests;
}

struct FaultBall {
    uint64_t key = no_key;
    size_t last = 0;
    std::vector<uint8_t> depth;
    std::vector<Node> queue;

    void fill(const Graph& g,const Query& q) {
        key = fault_key(q);
        if (depth.empty()) depth.resize(g.n,unreachable);
        for (Node v : queue) depth[v] = unreachable;
        queue.assign(1,q.s);
        depth[q.s] = 0;
        const auto& out = g.side[1];
        for (size_t i=0; i<queue.size(); ++i) {
            Node u = queue[i];
            if (depth[u]==max_hops) break;
            for (Edge e=out.offsets[u]; e<out.offsets[u+1]; ++e) {
                Node v = out.neighbors[e];
                if (e==q.failed || depth[v]!=unreachable) continue;
                depth[v] = depth[u]+1;
                queue.push_back(v);
            }
        }
    }

    size_t bytes() const { return depth.capacity()+queue.capacity()*sizeof(Node); }
};

struct OnlineLru {
    std::array<FaultBall,12> entries;
    size_t counter = 0, hits = 0;
    bool allows(const Graph& g,const Query& q) {
        FaultBall* least = &entries.front();
        for (auto& item : entries) {
            if (item.key==fault_key(q)) {
                item.last=++counter;
                ++hits;
                return item.depth[q.t]<=q.k;
            }
            if (item.last<least->last) least=&item;
        }
        least->fill(g,q);
        least->last=++counter;
        return least->depth[q.t]<=q.k;
    }
    size_t bytes() const {
        size_t result = sizeof(*this);
        for (const auto& item : entries) result += item.bytes();
        return result;
    }
};

enum Method { DIRECT, SEPARATOR, NEAR_TAIL, SUBTREE, POINT, LRU, GROUPED, ESTI, WITNESS };
constexpr std::array<std::string_view,9> names{
    "direct-rank","ssrp-separator","dso-near-tail","subtree-repair","bidirectional",
    "online-lru","grouped","esti-filter","double-witness"
};

size_t tree_bytes(const Tree& row) {
    return row.distance.capacity()*sizeof(int)+row.link.capacity()*sizeof(Edge)
         +(row.parent.capacity()+row.queue.capacity())*sizeof(Node)+row.alternate.capacity();
}

struct Measurement {
    std::string_view phase;
    size_t queries;
    Time build, query;
    size_t index, workspace, hits, warmup;
    long peak;
};

long peak_rss() {
    struct rusage usage {};
    getrusage(RUSAGE_SELF,&usage);
    return usage.ru_maxrss;
}

void verify(const Requests& input,const std::vector<uint8_t>& answers,size_t count) {
    for (size_t i=0;i<count;++i) {
        if (bool(answers[i])!=input[i].yes())
            throw std::runtime_error("query "+std::to_string(i)+" disagrees with frozen delete-edge oracle");
    }
}

std::vector<Measurement> measure(const Graph& g,const std::vector<Node>& sources,
                                 const Requests& input,const Requests& warm,
                                 const std::vector<size_t>& counts,Method method) {
    std::vector<uint8_t> answers(input.size());
    const auto started = Clock::now();
    std::vector<Node> mapping;
    std::vector<RankRow> direct;
    std::vector<ReplacementTable> replacements;
    std::vector<Tree> witness_a,witness_b;
    std::unique_ptr<Search> point;
    std::unique_ptr<OnlineLru> lru;
    size_t bytes=0;
    if (method==DIRECT) {
        mapping=sources;
        direct.reserve(mapping.size());
        RankBuilder builder(g);
        for (Node s : mapping) direct.push_back(builder.build(s,max_hops));
        for (const auto& row : direct) bytes+=row.bytes();
        bytes+=direct.capacity()*sizeof(RankRow);
    } else if (method==SEPARATOR || method==NEAR_TAIL || method==SUBTREE) {
        mapping=sources;
        replacements.reserve(mapping.size());
        for (Node s : mapping) {
            if (method==SEPARATOR) replacements.push_back(fault_baseline::ShortSeparatorSSRP(g,s).build());
            else if (method==NEAR_TAIL) replacements.push_back(fault_baseline::NearTailDSO(g,s).build());
#ifdef HAS_SUBTREE_SSRP
            else replacements.push_back(fault_baseline::SubtreeSSRP(g,s).build());
#else
            else throw std::runtime_error("subtree-repair was not compiled");
#endif
        }
        for (const auto& row : replacements) bytes+=row.bytes();
        bytes+=replacements.capacity()*sizeof(ReplacementTable);
    } else if (method==WITNESS) {
        mapping=sources;
        witness_a.reserve(mapping.size());
        witness_b.reserve(mapping.size());
        for (Node s : mapping) {
            witness_a.emplace_back(g,s,max_hops);
            witness_b.emplace_back(g,s,max_hops,true);
            bytes+=tree_bytes(witness_a.back())+tree_bytes(witness_b.back());
        }
        bytes+=(witness_a.capacity()+witness_b.capacity())*sizeof(Tree);
        point=std::make_unique<Search>(g);
    } else if (method==ESTI) {
        const auto& in=g.side[0];
        const auto& out=g.side[1];
        bytes=esti_fault_build(g.n,out.neighbors.size(),out.offsets.data(),out.neighbors.data(),
                               in.offsets.data(),in.neighbors.data());
        point=std::make_unique<Search>(g);
    } else if (method==POINT) point=std::make_unique<Search>(g);
    else if (method==LRU) lru=std::make_unique<OnlineLru>();
    bytes+=mapping.capacity()*sizeof(Node);
    const auto build=elapsed(started);

    std::vector<Measurement> rows;
    if (method==GROUPED) {
        for (size_t count : counts) {
            const auto start=Clock::now();
            std::vector<size_t> order(count);
            std::iota(order.begin(),order.end(),0);
            std::sort(order.begin(),order.end(),[&](size_t a,size_t b) {
                return fault_key(input[a].q)<fault_key(input[b].q);
            });
            FaultBall ball;
            size_t hits=0;
            for (size_t i : order) {
                const auto& q=input[i].q;
                if (ball.key!=fault_key(q)) ball.fill(g,q);
                else ++hits;
                answers[i]=ball.depth[q.t]<=q.k;
            }
            const auto time=elapsed(start);
            const size_t workspace=answers.capacity()+order.capacity()*sizeof(size_t)+ball.bytes();
            verify(input,answers,count);
            rows.push_back({"cold",count,build,time,0,workspace,hits,0,peak_rss()});
        }
        return rows;
    }

    auto workspace=[&] {
        return answers.capacity() + (point ? point->bytes() : 0) +
               (lru ? lru->bytes() : 0) + (method==ESTI ? esti_fault_workspace() : 0);
    };
    auto place=[&](Node s) { return size_t(std::lower_bound(mapping.begin(),mapping.end(),s)-mapping.begin()); };
    auto collect=[&](auto answer) {
        const auto start=Clock::now();
        size_t i=0;
        for (size_t count : counts) {
            for (; i<count; ++i) answers[i]=answer(input[i].q);
            const auto time=elapsed(start);
            rows.push_back({"cold",count,build,time,bytes,0,lru ? lru->hits : 0,0,0});
        }
        verify(input,answers,input.size());
        for (auto& row : rows) {
            row.workspace=workspace();
            row.peak=peak_rss();
        }

        if (!warm.empty() && method<=SUBTREE) {
            for (const auto& q : warm)
                if (answer(q.q)!=q.yes()) throw std::runtime_error("warm-up oracle mismatch");
            const auto heat=Clock::now();
            for (size_t j=0; j<input.size(); ++j) answers[j]=answer(input[j].q);
            const auto time=elapsed(heat);
            verify(input,answers,input.size());
            rows.push_back({"warm-replay",input.size(),build,time,bytes,workspace(),0,warm.size(),peak_rss()});
        }
    };
    switch (method) {
        case DIRECT: collect([&](const Query& q) { return direct[place(q.s)].allows(q); }); break;
        case SEPARATOR: case NEAR_TAIL: case SUBTREE:
            collect([&](const Query& q) { return replacements[place(q.s)].allows(q); }); break;
        case POINT: collect([&](const Query& q) { return point->run(q,true); }); break;
        case LRU: collect([&](const Query& q) { return lru->allows(g,q); }); break;
        case ESTI: collect([&](const Query& q) {
            return esti_fault_may_reach(q.s,q.t,q.k) && point->run(q,true);
        }); break;
        case WITNESS: collect([&](const Query& q) {
            size_t slot=place(q.s);
            const auto& row=witness_a[slot];
            return row.distance[q.t]>=0 && row.distance[q.t]<=q.k &&
                (row.witness_survives(q.t,q.failed) || witness_b[slot].witness_survives(q.t,q.failed) ||
                 point->run(q,true));
        }); break;
        case GROUPED: throw std::logic_error("grouped queries should be processed by batch");
    }
    return rows;
}
}

int main(int argc,char** argv) {
    if (argc!=9) throw std::invalid_argument(
        "break_even N EDGES SOURCES INPUT WARM|- OUTPUT REPEATS all|indexed|smoke");
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream source_input(argv[3]);
    std::vector<Node> sources;
    for (Node v; source_input>>v;) sources.push_back(v);
    if (!source_input.eof() || sources.empty()) throw std::runtime_error("invalid sources");
    std::sort(sources.begin(),sources.end());
    if (sources.back()>=g.n || std::adjacent_find(sources.begin(),sources.end())!=sources.end())
        throw std::runtime_error("out of range or duplicate source");
    auto requests=load_requests(argv[4],g,sources);
    Requests warm;
    if (std::string_view(argv[5])!="-") {
        warm=load_requests(argv[5],g,sources);
        if (warm.size()>128) warm.resize(128);
    }
    std::vector<size_t> counts;
    for (size_t q : {100,1000,5000,10000,15000,20000,30000,50000,100000,250000,1000000})
        if (q<requests.size()) counts.push_back(q);
    counts.push_back(requests.size());

    const std::filesystem::path output=argv[6];
    const int rounds=std::stoi(argv[7]);
    const std::string_view suite=argv[8];
    std::vector<Method> methods{DIRECT,SEPARATOR,NEAR_TAIL,SUBTREE};
    if (suite=="all") methods.insert(methods.end(),{POINT,LRU,GROUPED,ESTI,WITNESS});
    else if (suite=="smoke") methods.pop_back();
    else if (suite!="indexed") throw std::invalid_argument("unknown suite");
    if (rounds<1) throw std::invalid_argument("need positive repeat count");

    {
        std::ofstream out(output);
        out<<"phase\tmethod\tround\tqueries\tbuild_ns\tquery_ns\tindex_bytes\tworkspace_bytes\t"
            "peak_kib\thits\twarmup\n";
    }
    bool success=true;
    for (int round=0;round<rounds;++round) for (size_t offset=0;offset<methods.size();++offset) {
        const auto method=methods[(round+offset)%methods.size()];
        const auto pid=fork();
        if (pid<0) throw std::runtime_error("could not fork worker");
        if (!pid) {
            try {
                const auto rows=measure(g,sources,requests,warm,counts,method);
                std::ofstream out(output,std::ios::app);
                for (auto row : rows) {
                    out<<row.phase<<'\t'<<names[method]<<'\t'<<round<<'\t'<<row.queries
                        <<'\t'<<row.build<<'\t'<<row.query<<'\t'<<row.index<<'\t'<<row.workspace
                        <<'\t'<<row.peak<<'\t'<<row.hits<<'\t'<<row.warmup<<'\n';
                }
                out.flush();
                if (!out) throw std::runtime_error("could not save measurements");
                _exit(0);
            } catch (const std::exception& error) {
                std::cerr<<names[method]<<" round "<<round<<": "<<error.what()<<'\n';
                _exit(1);
            }
        }
        int status=0;
        if (waitpid(pid,&status,0)!=pid || status) {
            std::ofstream failure(output.string()+".failures",std::ios::app);
            failure<<names[method]<<'\t'<<round<<'\t'<<status<<'\n';
            success=false;
        }
    }
    return success ? 0 : 1;
}
