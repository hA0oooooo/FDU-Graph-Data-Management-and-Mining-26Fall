#include "rank.hpp"
#include <filesystem>
#include <iostream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using Clock = std::chrono::steady_clock;

int64_t elapsed(Clock::time_point t) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-t).count();
}

struct LayerRecord {
    uint32_t offset = 0;
    uint8_t first = unreachable;
    std::array<uint8_t,max_hops+1> end{};
};

class PerLayerRow {
    std::vector<uint64_t> masks;
    std::vector<uint32_t> prefix;
    std::vector<LayerRecord> rows;
    std::vector<Edge> entries;
    Node nodes, source;
    Edge edge_count;
    int cap;

    size_t position(Node target) const {
        if (masks.empty()) return target;
        const uint64_t bit=uint64_t(1)<<(target%64);
        const uint64_t mask=masks[target/64];
        if (!(mask&bit)) return rows.size();
        return prefix[target/64]+__builtin_popcountll(mask&(bit-1));
    }

    size_t begin(const LayerRecord& row,int k) const {
        return row.offset+(k ? row.end[k-1] : 0);
    }

public:
    explicit PerLayerRow(const RankRow& index)
        :masks(index.masks),prefix(index.prefix),nodes(index.nodes),source(index.source),
         edge_count(index.edge_count),cap(index.cap) {
        const auto& records=masks.empty() ? index.packed.rows : index.values;
        size_t count=0;
        for (const auto& record : records) {
            for (int j=0;j<record.size;++j)
                count+=record.last[j]-record.first+1;
        }
        if (count>UINT32_MAX) throw std::length_error("layer entry offset overflow");
        entries.reserve(count);
        rows.reserve(records.size());
        for (const auto& record : records) {
            LayerRecord row;
            row.first=record.first;
            row.offset=entries.size();
            for (int k=record.first;k<=cap;++k) {
                for (int j=0;j<record.size;++j) {
                    if (k<=record.last[j]) entries.push_back(record.edges[j]);
                }
                row.end[k]=entries.size()-row.offset;
            }
            rows.push_back(row);
        }
    }

    bool allows(const Query& q) const {
        if (q.s!=source || q.t>=nodes || q.failed>=edge_count || q.k<0 || q.k>cap)
            throw std::out_of_range("query outside per-layer row");
        const auto i=position(q.t);
        if (i==rows.size() || rows[i].first>q.k) return false;
        const auto& r=rows[i];
        for (size_t at=begin(r,q.k);at<r.offset+r.end[q.k];++at)
            if (entries[at]==q.failed) return false;
        return true;
    }

    void verify(const RankRow& original) const {
        const auto& records=masks.empty() ? original.packed.rows : original.values;
        for (size_t j=0;j<records.size();++j) {
            const auto& row=rows[j];
            if (row.first!=records[j].first) throw std::logic_error("first layer mismatch");
            for (int k=row.first;k<=cap;++k) {
                auto expected=records[j].at(k);
                auto from=begin(row,k);
                if (row.offset+row.end[k]-from!=expected.size)
                    throw std::logic_error("certificate length mismatch");
                for (size_t i=0;i<expected.size;++i) {
                    if (entries[from+i]!=expected.edges[i])
                        throw std::logic_error("certificate edge mismatch");
                }
            }
        }
    }

    size_t bytes() const {
        return masks.capacity()*sizeof(uint64_t)+prefix.capacity()*sizeof(uint32_t)
            +rows.capacity()*sizeof(LayerRecord)+entries.capacity()*sizeof(Edge);
    }

    size_t records() const { return entries.size(); }
};

struct Request {
    Query query;
    bool expected;
};

std::vector<Request> read_requests(const std::filesystem::path& path) {
    std::ifstream input(path);
    std::string heading;
    std::getline(input,heading);
    std::vector<Request> result;
    Query q;
    int before,after;
    while (input>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>before>>after)
        result.push_back({q,after<=q.k});
    if (!input.eof() || result.empty()) throw std::runtime_error("invalid query table");
    return result;
}

template<class Row>
int64_t benchmark(const std::vector<Row>& rows,const std::vector<Node>& sources,
                  const std::vector<Request>& workload,size_t repeats) {
    std::vector<uint8_t> results(workload.size());
    auto answer=[&] {
        for (size_t i=0;i<workload.size();++i) {
            const auto& q=workload[i].query;
            const auto j=std::lower_bound(sources.begin(),sources.end(),q.s)-sources.begin();
            results[i]=rows[j].allows(q);
        }
    };
    auto verify=[&] {
        for (size_t i=0;i<workload.size();++i) {
            if (bool(results[i])!=workload[i].expected)
                throw std::runtime_error("representation query disagrees with independent BFS");
        }
    };
    answer();
    verify();
    int64_t duration=0;
    for (size_t m=0;m<repeats;++m) {
        auto start=Clock::now();
        answer();
        duration+=elapsed(start);
        verify();
    }
    return duration;
}

template<class Row>
size_t size_of(const std::vector<Row>& rows) {
    size_t result=rows.capacity()*sizeof(Row);
    for (const auto& row : rows) result+=row.bytes();
    return result;
}

void compare(const Graph& g,const std::vector<Node>& sources,
             const std::vector<std::filesystem::path>& streams) {
    std::vector<RankRow> ranks;
    ranks.reserve(sources.size());
    {
        RankBuilder builder(g);
        for (Node s : sources) ranks.push_back(builder.build(s,max_hops));
    }
    Count compressed_edges=0;
    size_t directory_bytes=0;
    for (const auto& row : ranks) {
        const auto& values=row.masks.empty() ? row.packed.rows : row.values;
        for (const auto& value : values) compressed_edges+=value.size;
        directory_bytes+=row.masks.capacity()*sizeof(uint64_t)+row.prefix.capacity()*sizeof(uint32_t);
    }
    constexpr size_t repeats=64;
    std::cout<<"profile\tround\tqueries\tpasses\tinterval_ns\tlayer_ns\tinterval_bytes\tlayer_bytes\t"
        "directory_bytes\tinterval_entries\tlayer_entries\tinterval_copy_ns\tlayer_encode_ns\n";
    for (const auto& stream : streams) {
        const auto queries=read_requests(stream);
        for (int round=0;round<5;++round) {
            std::vector<PerLayerRow> layers;
            std::vector<RankRow> copied;
            auto interval_copy=Clock::now();
            copied=ranks;
            const auto interval_copy_ns=elapsed(interval_copy);
            auto layer_encode=Clock::now();
            layers.reserve(ranks.size());
            for (const auto& row : ranks) layers.emplace_back(row);
            const auto layer_encode_ns=elapsed(layer_encode);
            Count repeated_edges=0;
            for (size_t i=0;i<layers.size();++i) {
                repeated_edges+=layers[i].records();
                layers[i].verify(copied[i]);
            }
            int64_t compact,expanded;
            if (round%2) {
                expanded=benchmark(layers,sources,queries,repeats);
                compact=benchmark(copied,sources,queries,repeats);
            } else {
                compact=benchmark(copied,sources,queries,repeats);
                expanded=benchmark(layers,sources,queries,repeats);
            }
            std::cout<<stream.stem().string()<<'\t'<<round<<'\t'<<queries.size()<<'\t'<<repeats
                     <<'\t'<<compact<<'\t'<<expanded<<'\t'<<size_of(copied)<<'\t'<<size_of(layers)
                     <<'\t'<<directory_bytes<<'\t'<<compressed_edges<<'\t'<<repeated_edges<<'\t'
                     <<interval_copy_ns<<'\t'<<layer_encode_ns<<'\n';
        }
    }
}

void profile(const Graph& g,const std::vector<Node>& sources) {
    // Keep the one-source prefix first for comparison with the four-source workload.
    std::cout<<"sources\tround\tbuild_ns\tindex_bytes\tpeak_kib\treached\tscans\tmerges\t"
        "propagate_ns\tencode_ns\tprepare_ns\n";
    auto do_build=[&](size_t count,int round) {
        const auto start=Clock::now();
        std::vector<RankRow> ranks;
        ranks.reserve(count);
        RankBuildStats stats;
        auto ready=Clock::now();
        int64_t init_ns=0;
        {
            RankBuilder builder(g);
            init_ns=elapsed(ready);
            for (size_t i=0;i<count;++i) {
                if (round<0)
                    ranks.push_back(builder.build<true,false,false,true>(sources[i],max_hops,&stats));
                else
                    ranks.push_back(builder.build(sources[i],max_hops));
            }
        }
        const auto build_ns=elapsed(start);
        rusage usage{};
        getrusage(RUSAGE_SELF,&usage);
        std::cout<<count<<'\t'<<round<<'\t'<<build_ns<<'\t'<<size_of(ranks)<<'\t'<<usage.ru_maxrss
                 <<'\t'<<stats.reached<<'\t'<<stats.scans<<'\t'<<stats.merges<<'\t'
                 <<std::chrono::duration_cast<std::chrono::nanoseconds>(stats.propagate).count()<<'\t'
                 <<std::chrono::duration_cast<std::chrono::nanoseconds>(stats.encode).count()<<'\t'
                 <<init_ns+std::chrono::duration_cast<std::chrono::nanoseconds>(stats.prepare).count()<<'\n';
    };
    const std::vector<size_t> counts=sources.size()==1 ? std::vector<size_t>{1} :
                                                        std::vector<size_t>{1,sources.size()};
    std::cout.flush();
    for (int round=-1;round<5;++round) {
        for (size_t i=0;i<counts.size();++i) {
            const size_t count=counts[(i+round+1)%counts.size()];
            const pid_t child=fork();
            if (child<0) throw std::runtime_error("could not start capacity worker");
            if (!child) {
                do_build(count,round);
                std::cout.flush();
                _exit(0);
            }
            int status=0;
            if (waitpid(child,&status,0)!=child || status)
                throw std::runtime_error("capacity worker failed");
        }
    }
}
}

int main(int argc,char** argv) {
    if (argc<4) throw std::invalid_argument("representation N EDGES SOURCES [WORKLOAD.tsv ...]");
    const auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream source_file(argv[3]);
    std::vector<Node> sources;
    for (Node root;source_file>>root;) sources.push_back(root);
    if (sources.empty()) throw std::runtime_error("missing sources");
    if (argc==4) {
        profile(graph,sources);
        return 0;
    }
    std::sort(sources.begin(),sources.end());
    std::vector<std::filesystem::path> streams(argv+4,argv+argc);
    compare(graph,sources,streams);
}
