#include "rank.hpp"
#include "../baselines/failure/subtree.hpp"
#include <filesystem>
#include <iostream>
#include <memory>

namespace {
using namespace failure_reach;
using namespace fault_baseline;
using Clock = std::chrono::steady_clock;

int64_t elapsed(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

struct IntervalException {
    static constexpr uint64_t vacant = UINT64_MAX;
    uint64_t key = vacant;
    uint8_t last = 0;
};

class DirectExceptionRow {
    std::vector<Node> rank;
    std::vector<uint8_t> tag;
    std::vector<IntervalException> exceptions;

    static uint64_t hash(uint64_t value) {
        value ^= value >> 33;
        value *= UINT64_C(0xff51afd7ed558ccd);
        return value ^ (value >> 33);
    }

    template<class Action>
    static void changed(const ReplacementTable& base,Node v,Action visit) {
        const auto& row=base.rows[v];
        for (Node r=v; base.rows[r].original; r=base.rows[r].parent) {
            const auto& edge=base.rows[r];
            const auto after=row.failed[edge.original-1];
            if (after>row.original) visit((uint64_t(v)<<32)|edge.incoming,after-1);
        }
    }

public:
    explicit DirectExceptionRow(const ReplacementTable& base):rank(base.rank),tag(base.rows.size()) {
        size_t count=0;
        for (Node v=0;v<base.rows.size();++v) {
            tag[v]=base.rows[v].original<<1;
            changed(base,v,[&](uint64_t,int) { ++count; tag[v]|=1; });
        }
        if (!count) return;
        size_t capacity=1;
        while (capacity<count*2) capacity*=2;
        exceptions.resize(capacity);
        for (Node v=0;v<base.rows.size();++v) {
            if (!(tag[v]&1)) continue;
            changed(base,v,[&](uint64_t key,int last) {
                const size_t mask=exceptions.size()-1;
                size_t i=hash(key)&mask;
                while (exceptions[i].key!=IntervalException::vacant) i=(i+1)&mask;
                exceptions[i]={key,uint8_t(last)};
            });
        }
    }

    bool allows(const Query& q) const {
        const Node v=rank[q.t];
        if (v==absent || int(tag[v]>>1)>q.k) return false;
        if (!(tag[v]&1)) return true;
        const auto key=(uint64_t(v)<<32)|q.failed;
        const size_t mask=exceptions.size()-1;
        for (size_t i=hash(key)&mask; ; i=(i+1)&mask) {
            if (exceptions[i].key==IntervalException::vacant) return true;
            if (exceptions[i].key==key) return q.k>exceptions[i].last;
        }
    }

    size_t bytes() const {
        return rank.capacity()*sizeof(Node)+tag.capacity()
            +exceptions.capacity()*sizeof(IntervalException);
    }
};

struct Request { Query q; bool expected; };

std::vector<Request> queries_from(const std::filesystem::path& path) {
    std::ifstream f(path);
    std::string header;
    std::getline(f,header);
    Query q;
    int original,after;
    std::vector<Request> requests;
    while (f>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>original>>after)
        requests.push_back({q,after<=q.k});
    if (!f.eof() || requests.empty())
        throw std::runtime_error("invalid workload");
    return requests;
}

template<class Row>
int64_t measure(const std::vector<Row>& rows,const std::vector<Node>& sources,
                const std::vector<Request>& queries,size_t passes,Node nodes,Edge edges) {
    std::vector<uint8_t> answers(queries.size());
    const auto execute=[&] {
        for (size_t i=0; i<queries.size(); ++i) {
            const auto& q=queries[i].q;
            const auto place=std::lower_bound(sources.begin(),sources.end(),q.s);
            if (place==sources.end() || *place!=q.s || q.t>=nodes
                    || q.failed>=edges || q.k<0 || q.k>max_hops)
                throw std::out_of_range("workload outside index domain");
            const auto& row=rows[place-sources.begin()];
            if constexpr (std::is_same_v<Row,RankRow>) {
                const auto* record=row.lookup(q.t);
                answers[i]=record && record->allows(q.failed,q.k);
            } else {
                answers[i]=row.allows(q);
            }
        }
    };
    const auto verify=[&] {
        for (size_t i=0; i<queries.size(); ++i)
            if (bool(answers[i])!=queries[i].expected)
                throw std::runtime_error("lookup disagrees with independent deletion oracle");
    };
    execute();
    verify();
    int64_t duration=0;
    for (size_t pass=0;pass<passes;++pass) {
        auto start=Clock::now();
        execute();
        duration+=elapsed(start);
        verify();
    }
    return duration;
}

template<class Row>
size_t bytes(const std::vector<Row>& rows) {
    size_t total=rows.capacity()*sizeof(Row);
    for (const auto& row : rows) total+=row.bytes();
    return total;
}
}

int main(int argc,char** argv) {
    if (argc<5) throw std::invalid_argument("showcase_lookup N EDGES SOURCES WORKLOAD...");
    const auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    std::vector<Node> roots;
    std::ifstream sources(argv[3]);
    for (Node s;sources>>s;) roots.push_back(s);
    if (roots.empty()) throw std::runtime_error("empty source list");
    std::sort(roots.begin(),roots.end());
    std::vector<RankRow> direct;
    std::vector<ReplacementTable> native;
    std::vector<DirectExceptionRow> hash_rows;
    direct.reserve(roots.size());
    native.reserve(roots.size());
    hash_rows.reserve(roots.size());
    auto build=Clock::now();
    {
        RankBuilder builder(g);
        for (Node s : roots) direct.push_back(builder.build(s,max_hops));
    }
    const auto direct_build=elapsed(build);
    build=Clock::now();
    for (Node s : roots) native.push_back(SubtreeSSRP(g,s).build());
    const auto native_build=elapsed(build);
    build=Clock::now();
    for (const auto& row : native) hash_rows.emplace_back(row);
    const auto convert=elapsed(build);
    const size_t storage[]={bytes(direct),bytes(native),bytes(hash_rows)};
    const int64_t builds[]={direct_build,native_build,native_build+convert};
    constexpr int repetitions=5;
    constexpr int passes=64;
    const char* names[]={"direct-rank","subtree-native","subtree-exceptions"};
    std::cout<<"profile\tround\tmethod\trequests\tpasses\tquery_ns\tindex_bytes\tbuild_ns\t"
        "conversion_ns\n";
    for (int arg=4;arg<argc;++arg) {
        const auto queries=queries_from(argv[arg]);
        for (const auto& item : queries) {
            const auto& q=item.q;
            if (q.t>=g.n || q.failed>=g.side[1].neighbors.size() || q.k<0 || q.k>max_hops
                    || !std::binary_search(roots.begin(),roots.end(),q.s))
                throw std::runtime_error("workload outside index domain");
        }
        for (int r=0;r<repetitions;++r) {
            for (int i=0;i<3;++i) {
                int option=(i+r)%3;
                int64_t query=0;
                switch (option) {
                    case 0: query=measure(direct,roots,queries,passes,g.n,g.side[1].neighbors.size()); break;
                    case 1: query=measure(native,roots,queries,passes,g.n,g.side[1].neighbors.size()); break;
                    case 2: query=measure(hash_rows,roots,queries,passes,g.n,g.side[1].neighbors.size()); break;
                }
                std::cout<<std::filesystem::path(argv[arg]).stem().string()<<'\t'<<r<<'\t'
                         <<names[option]<<'\t'<<queries.size()<<'\t'<<passes<<'\t'<<query<<'\t'
                         <<storage[option]<<'\t'<<builds[option]<<'\t'<<(option==2 ? convert : 0)<<'\n';
            }
        }
    }
}
