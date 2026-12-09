#include "block_directory.hpp"

#include <atomic>
#include <iostream>
#include <string_view>

namespace {
using namespace failure_reach;
using Clock=std::chrono::steady_clock;

int64_t elapsed(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

struct Request {
    Query query;
    bool expected;
};

std::vector<Request> load_requests(const char* path) {
    std::ifstream file(path);
    if (!file) throw std::runtime_error("could not open workload");
    std::string header;
    std::getline(file,header);
    if (header!="source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted")
        throw std::runtime_error("invalid frozen workload header");
    std::vector<Request> requests;
    Query q;
    int original, deleted;
    while (file>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>original>>deleted)
        requests.push_back({q,deleted<=q.k});
    if (!file.eof() || requests.empty()) throw std::runtime_error("invalid frozen workload rows");
    return requests;
}

size_t directory_bytes(const RankRow& row) {
    return row.masks.capacity()*sizeof(uint64_t)+row.prefix.capacity()*sizeof(uint32_t);
}

template<unsigned Width>
size_t directory_bytes(const BlockDirectory<Width>& row) {
    return row.directory_bytes();
}

template<class Row>
size_t index_bytes(const std::vector<Row>& index) {
    size_t bytes=index.capacity()*sizeof(Row);
    for (const auto& row : index) bytes+=row.bytes();
    return bytes;
}

template<class Row>
size_t directories(const std::vector<Row>& index) {
    size_t sum=0;
    for (const auto& row : index) sum+=directory_bytes(row);
    return sum;
}

template<class Row>
void verify_records(const std::vector<RankRow>& originals, const std::vector<Row>& indexes) {
    for (size_t i=0; i<originals.size(); ++i) {
        const auto& original=originals[i];
        const auto& candidate=indexes[i];
        size_t n_records=0;
        for (Node v=0; v<original.nodes; ++v) {
            const auto* before=original.lookup(v);
            const auto* after=candidate.lookup(v);
            if (bool(before)!=bool(after)) throw std::runtime_error("rank directory disagrees on membership");
            if (!before) continue;
            ++n_records;
            if (before->first!=after->first || before->size!=after->size ||
                before->edges!=after->edges || before->last!=after->last)
                throw std::runtime_error("rank directory changed a witness record");
        }
        if (n_records!=candidate.record_count()) throw std::runtime_error("extra witness records");
    }
}

template<class Row>
void run_profile(std::ofstream& output, std::string_view method, std::string_view profile,
                 int round, const std::vector<Node>& sources, const std::vector<Row>& indexes,
                 const std::vector<Request>& requests, size_t dense_rows,
                 int64_t rank_build, int64_t extra_conversion) {
    auto locate=[&](const Query& q) {
        return std::lower_bound(sources.begin(),sources.end(),q.s)-sources.begin();
    };

    size_t empty_blocks=0, true_answers=0, original_misses=0;
    for (auto& record : requests) {
        const auto& q=record.query;
        const auto i=locate(q);
        if (size_t(i)==sources.size() || sources[i]!=q.s)
            throw std::runtime_error("workload source is not frozen");
        if (indexes[i].allows(q)!=record.expected)
            throw std::runtime_error("directory query disagrees with frozen deletion oracle");
        true_answers+=record.expected;
        original_misses+=indexes[i].lookup(q.t)==nullptr;
        if constexpr (requires {indexes[i].empty_block(q.t);}) {
            empty_blocks+=indexes[i].empty_block(q.t);
        }
    }

    constexpr size_t passes=1024;
    size_t yes=0;
    const auto start=Clock::now();
    for (size_t pass=0; pass<passes; ++pass) {
        for (const auto& record : requests) {
            const auto& q=record.query;
            yes+=indexes[locate(q)].allows(q);
        }
        std::atomic_signal_fence(std::memory_order_seq_cst);
    }
    const auto time_ns=elapsed(start);
    if (yes!=passes*true_answers) throw std::runtime_error("timed workload answer mismatch");
    output<<method<<'\t'<<profile<<'\t'<<round<<'\t'<<requests.size()<<'\t'<<passes*requests.size()
          <<'\t'<<time_ns<<'\t'<<rank_build<<'\t'<<extra_conversion<<'\t'
          <<index_bytes(indexes)+sources.capacity()*sizeof(Node)<<'\t'<<directories(indexes)
          <<'\t'<<dense_rows<<'\t'<<original_misses<<'\t'<<empty_blocks<<'\n';
}
}

int main(int argc,char** argv) {
    if (argc!=7) throw std::invalid_argument(
        "block_directory_eval N EDGES SOURCES NATURAL_LONG FLIP_50 OUTPUT");
    const auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream sources_file(argv[3]);
    std::vector<Node> sources;
    for (Node s; sources_file>>s;) sources.push_back(s);
    std::sort(sources.begin(),sources.end());
    if (sources.empty() || std::adjacent_find(sources.begin(),sources.end())!=sources.end())
        throw std::runtime_error("invalid frozen source group");
    const auto natural=load_requests(argv[4]);
    const auto high_flip=load_requests(argv[5]);
    std::ofstream output(argv[6]);
    if (!output) throw std::runtime_error("could not open result table");
    output<<"method\tprofile\tround\trequests\ttimed_queries\tquery_ns\trank_build_ns\t"
             "conversion_ns\tindex_bytes\tdirectory_bytes\tdense_rank_rows\ttarget_misses\tempty_blocks\n";

    const auto started=Clock::now();
    RankBuilder build(graph);
    std::vector<RankRow> original;
    original.reserve(sources.size());
    for (auto source : sources) original.push_back(build.build(source,max_hops));
    const auto rank_build=elapsed(started);
    const auto dense_rows=std::count_if(original.begin(),original.end(),
                                       [](const RankRow& row) { return !row.packed.rows.empty(); });
    const auto begin_256=Clock::now();
    std::vector<BlockDirectory<256>> small;
    small.reserve(sources.size());
    for (const auto& row : original) small.emplace_back(row);
    const auto conversion_256=elapsed(begin_256);
    const auto begin_1024=Clock::now();
    std::vector<BlockDirectory<1024>> large;
    large.reserve(sources.size());
    for (const auto& row : original) large.emplace_back(row);
    const auto conversion_1024=elapsed(begin_1024);
    verify_records(original,small);
    verify_records(original,large);
    constexpr std::array<std::array<int,3>,5> order{{
        {0,1,2},{2,0,1},{1,2,0},{2,1,0},{1,0,2}
    }};
    for (size_t round=0; round<order.size(); ++round) {
        const auto measure=[&](std::string_view profile,const std::vector<Request>& requests) {
            for (int method : order[round]) {
                if (method==0) run_profile(output,"native",profile,round,sources,original,requests,
                                            dense_rows,rank_build,0);
                if (method==1) run_profile(output,"block-256",profile,round,sources,small,requests,
                                            dense_rows,rank_build,conversion_256);
                if (method==2) run_profile(output,"block-1024",profile,round,sources,large,requests,
                                            dense_rows,rank_build,conversion_1024);
            }
        };
        if (round%2) {
            measure("flip-50",high_flip);
            measure("natural-long",natural);
        } else {
            measure("natural-long",natural);
            measure("flip-50",high_flip);
        }
    }
    if (!output) throw std::runtime_error("could not save result table");
}
