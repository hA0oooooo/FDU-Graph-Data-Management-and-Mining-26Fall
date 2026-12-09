#include "rank.hpp"
#include "../baselines/failure/subtree.hpp"
#include <filesystem>
#include <iostream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using namespace std::chrono;
using Clock = steady_clock;

template<class Duration>
int64_t ns(Duration duration) { return duration_cast<nanoseconds>(duration).count(); }

RankRow encode_replacements(const Graph& g, Node source,
                            const fault_baseline::ReplacementTable& table,
                            std::vector<Node>& reached) {
    if (RankRow::sparse(g.n,reached.size())) std::sort(reached.begin(),reached.end());
    return RankRow(g,source,max_hops,reached,[&](Node target) {
        const auto& distance = table.rows[table.rank[target]];
        Milestones entry;
        entry.first = distance.original;
        for (Node r=table.rank[target]; table.rows[r].original; r=table.rows[r].parent) {
            const auto& step = table.rows[r];
            const int after = distance.failed[step.original-1];
            if (after <= distance.original) continue;
            entry.edges[entry.size] = step.incoming;
            entry.last[entry.size++] = after-1;
        }
        return entry;
    });
}

uint64_t canonical(const std::vector<RankRow>& rows) {
    uint64_t digest = 14695981039346656037ULL;
    auto add = [&](uint32_t value) {
        for (unsigned shift=0; shift<32; shift+=8) {
            digest ^= (value>>shift)&255;
            digest *= 1099511628211ULL;
        }
    };
    for (const auto& row : rows) {
        add(row.source);
        add(row.cap);
        for (Node v=0; v<row.nodes; ++v) {
            const auto* entry = row.lookup(v);
            if (!entry) continue;
            add(v);
            add(entry->first);
            add(entry->size);
            for (int i=0; i<entry->size; ++i) {
                add(entry->edges[i]);
                add(entry->last[i]);
            }
        }
    }
    return digest;
}

const std::array<std::string,9> methods{
    "sparse-full","sparse-delta","dense-full","dense-delta","sparse-empty","ssrp","dso","subtree","fresh-direct"
};

template<bool Measure>
void build(const Graph& graph,const std::vector<Node>& sources,int method,int round,
           const std::filesystem::path& path) {
    std::vector<RankRow> rows;
    rows.reserve(sources.size());
    RankBuildStats stats;
    Clock::duration replacement{}, conversion{};
    auto start = Clock::now();
    Clock::duration init{};
    if (method == 8) {
        for (Node s : sources) {
            const auto allocate = Clock::now();
            RankBuilder builder(graph);
            if constexpr (Measure) init += Clock::now()-allocate;
            rows.push_back(builder.build<true,false,false,Measure>(s,max_hops,&stats));
        }
    } else if (method < 5) {
        RankBuilder builder(graph);
        if constexpr (Measure) init=Clock::now()-start;
        for (Node s : sources) {
            switch (method) {
                case 0: rows.push_back(builder.build<false,false,false,Measure>(s,max_hops,&stats)); break;
                case 1: rows.push_back(builder.build<true,false,false,Measure>(s,max_hops,&stats)); break;
                case 2: rows.push_back(builder.build<false,true,false,Measure>(s,max_hops,&stats)); break;
                case 3: rows.push_back(builder.build<true,true,false,Measure>(s,max_hops,&stats)); break;
                case 4: rows.push_back(builder.build<true,false,true,Measure>(s,max_hops,&stats)); break;
            }
        }
    } else {
        for (Node s : sources) {
            auto before = Clock::now();
            std::vector<Node> reached;
            auto distances = [&] {
                if (method==5) return fault_baseline::ShortSeparatorSSRP(graph,s).build(&reached);
                if (method==6) return fault_baseline::NearTailDSO(graph,s).build(&reached);
                return fault_baseline::SubtreeSSRP(graph,s).build(&reached);
            }();
            auto encoded = Clock::now();
            rows.push_back(encode_replacements(graph,s,distances,reached));
            replacement += encoded-before;
            conversion += Clock::now()-encoded;
        }
    }
    auto total = Clock::now()-start;
    rusage peak{};
    getrusage(RUSAGE_SELF,&peak);
    size_t bytes=rows.capacity()*sizeof(RankRow);
    for (const auto& row : rows) bytes+=row.bytes();
    uint64_t digest=Measure ? canonical(rows) : 0;
    std::ofstream out(path,std::ios::app);
    out<<methods[method]<<'\t'<<round<<'\t'<<ns(total)<<'\t'<<peak.ru_maxrss<<'\t'<<bytes
       <<'\t'<<digest<<'\t'<<ns(replacement)<<'\t'<<ns(conversion)
       <<'\t'<<ns(init+stats.prepare)<<'\t'<<ns(stats.propagate)<<'\t'<<ns(stats.sort)
       <<'\t'<<ns(stats.encode)<<'\t'<<ns(stats.reset)
       <<'\t'<<stats.reached<<'\t'<<stats.active<<'\t'<<stats.changed<<'\t'<<stats.scans
       <<'\t'<<stats.merges<<'\t'<<stats.empty;
    for (auto count : stats.witness_lengths) out<<'\t'<<count;
    out<<'\n';
    if (!out) throw std::runtime_error("could not write build result");
}

Graph examples(const std::string& name) {
    constexpr Node n=4096;
    std::vector<std::pair<Node,Node>> edges;
    if (name=="chain") {
        for (Node v=1; v<n; ++v) edges.emplace_back(v-1,v);
    } else if (name=="diamonds") {
        for (Node v=0; v+3<n; v+=3) {
            edges.emplace_back(v,v+1); edges.emplace_back(v,v+2);
            edges.emplace_back(v+1,v+3); edges.emplace_back(v+2,v+3);
        }
    } else if (name=="hub") {
        for (Node v=1; v<n; ++v) {
            edges.emplace_back(0,v); edges.emplace_back(v,0);
            if (v+1<n) edges.emplace_back(v,v+1);
        }
    } else if (name=="bridge") {
        for (Node block=0; block<n; block+=16) {
            for (Node v=block; v<block+16; ++v) {
                edges.emplace_back(v,block+(v+1-block)%16);
                edges.emplace_back(v,block+(v+5-block)%16);
            }
            if (block+16<n) edges.emplace_back(block,block+16);
        }
    } else throw std::invalid_argument("unknown synthetic graph");
    std::sort(edges.begin(),edges.end());
    return Graph(n,edges);
}
}

int main(int argc,char** argv) {
    if (argc!=7)
        throw std::invalid_argument("review_build N EDGES SOURCES RESULT REPEATS METHODS");
    const auto graph=std::string(argv[1])=="synthetic" ? examples(argv[2]) :
                                                      Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream selected(argv[3]);
    std::vector<Node> sources;
    for (Node root; selected>>root;) sources.push_back(root);
    const std::filesystem::path output=argv[4];
    const int repeats=std::stoi(argv[5]), count=std::stoi(argv[6]);
    if (sources.empty() || count<2 || count>int(methods.size()))
        throw std::invalid_argument("missing sources or unsupported method count");
    std::ofstream(output)<<"method\tround\tbuild_ns\tpeak_kib\tindex_bytes\tdigest\treplacement_ns\t"
        "conversion_ns\tinit_ns\tpropagate_ns\tsort_ns\tencode_ns\treset_ns\treached\tactivations\t"
        "changes\tscans\tmerges\tempty\tlen0\tlen1\tlen2\tlen3\tlen4\tlen5\tlen6\n";
    for (int round=-1; round<repeats; ++round) {
        for (int j=0; j<count; ++j) {
            const int method=(j+round+1)%count;
            const pid_t pid=fork();
            if (pid<0) throw std::runtime_error("cannot fork build worker");
            if (!pid) {
                if (round<0) build<true>(graph,sources,method,round,output);
                else build<false>(graph,sources,method,round,output);
                _exit(0);
            }
            int status=0;
            if (waitpid(pid,&status,0)!=pid || status) {
                std::ofstream failure(output.string()+".failures",std::ios::app);
                failure<<methods[method]<<'\t'<<round<<'\t'<<status<<'\n';
            }
        }
    }
}
