#include "inline_records.hpp"
#include "replacement_layout.hpp"
#include "../baselines/failure/subtree.hpp"
#include <atomic>
#include <iostream>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using namespace fault_baseline;
using Clock=std::chrono::steady_clock;
using Inlined=InlineRecordRow<true,true>;

struct CheckedReplacement {
    ReplacementTable table;
    Node nodes,source;
    Edge edges;
    int cap;
    bool allows(const Query& q) const {
        if (q.s!=source || q.t>=nodes || q.failed>=edges || q.k<0 || q.k>cap)
            throw std::out_of_range("query outside replacement row");
        return table.allows(q);
    }
    size_t bytes() const { return table.bytes(); }
};
struct Stream {
    std::vector<Query> q;
    std::vector<uint8_t> expected;
    explicit Stream(const char* path) {
        std::ifstream in(path);
        std::string header;
        std::getline(in,header);
        if (header!="source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted")
            throw std::runtime_error("unexpected stream header");
        Query item;
        int original,after;
        while (in>>item.s>>item.t>>item.k>>item.failed>>item.u>>item.v>>original>>after) {
            q.push_back(item); expected.push_back(after<=item.k);
        }
        if (!in.eof() || q.empty()) throw std::runtime_error("invalid stream");
    }
};

template<class Row>
void pass(const std::vector<Row>& rows,const std::vector<Node>& sources,
          const Stream& stream,std::vector<uint8_t>& answers) {
    for (size_t j=0;j<stream.q.size();++j) {
        const auto& q=stream.q[j];
        const auto slot=std::lower_bound(sources.begin(),sources.end(),q.s)-sources.begin();
        answers[j]=rows.at(slot).allows(q);
    }
}

int64_t elapsed(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

template<class Row>
void measure(const Graph& graph,const std::vector<Node>& sources,const Stream& warm,
             const Stream& test,int round,const char* method,const char* output) {
    std::vector<Row> rows;
    auto start=Clock::now();
    rows.reserve(sources.size());
    if constexpr(std::is_same_v<Row,CheckedReplacement>) {
        for (Node s:sources)
            rows.push_back({SubtreeSSRP(graph,s).build(),graph.n,s,Edge(graph.side[1].neighbors.size()),max_hops});
    } else {
        RankBuilder builder(graph);
        for (Node s:sources) rows.push_back(builder.build<true,false,false,false,Row>(s,max_hops));
    }
    const auto build=elapsed(start);
    size_t bytes=sources.size()*sizeof(Node)+rows.capacity()*sizeof(Row);
    for (const auto& r:rows) bytes+=r.bytes();
    std::vector<uint8_t> pre(warm.q.size()),answers(test.q.size());
    pass(rows,sources,warm,pre);
    if (pre!=warm.expected) throw std::runtime_error("disjoint warm-up mismatch");
    start=Clock::now();
    pass(rows,sources,test,answers);
    auto first=elapsed(start);
    if (answers!=test.expected) throw std::runtime_error("first answer mismatch");
    const size_t repetitions=(1000000+test.q.size()-1)/test.q.size();
    start=Clock::now();
    for (size_t i=0;i<repetitions;++i) {
        pass(rows,sources,test,answers);
        std::atomic_signal_fence(std::memory_order_seq_cst);
    }
    const auto hot=elapsed(start);
    if (answers!=test.expected) throw std::runtime_error("replay answer mismatch");
    std::ofstream out(output,std::ios::app);
    out<<round<<'\t'<<method<<'\t'<<build<<'\t'<<bytes<<'\t'<<test.q.size()
       <<'\t'<<first<<'\t'<<repetitions*test.q.size()<<'\t'<<hot<<'\n';
    out.close();
    if (!out) throw std::runtime_error("failed to store timing");
}

// Compare fields individually so indeterminate ABI padding does not enter the test.
void same_table(const ReplacementTable& reference,const ReplacementTable& peer) {
    if (reference.rank!=peer.rank || reference.rows.size()!=peer.rows.size() || reference.bytes()!=peer.bytes())
        throw std::runtime_error("replacement directory or capacity mismatch");
    for (size_t i=0;i<reference.rows.size();++i) {
        const auto& a=reference.rows[i]; const auto& b=peer.rows[i];
        if (a.parent!=b.parent || a.incoming!=b.incoming || a.original!=b.original || a.failed!=b.failed)
            throw std::runtime_error("replacement row fields differ");
    }
}
void verify(const Graph& graph,const std::vector<Node>& sources,const char* path) {
    std::ofstream out(path);
    out<<"source\ttargets_checked\treached\ttree_edge_distances\tchanged_intervals\tnative_payload_B\n";
    RankBuilder builder(graph);
    for (Node s:sources) {
        std::vector<Node> reached;
        auto base=SubtreeSSRP(graph,s).build(&reached);
        same_table(base,ShortSeparatorSSRP(graph,s).build());
        same_table(base,NearTailDSO(graph,s).build());
        auto converted=encode_replacements(graph,s,base,reached);
        auto direct=builder.build(s,max_hops);
        uint64_t witnesses=0,intervals=0;
        for (Node t=0;t<graph.n;++t) {
            auto* a=converted.lookup(t); auto* b=direct.lookup(t);
            if (bool(a)!=bool(b)) throw std::runtime_error("first reach mismatch");
            if (!a) continue;
            if (a->first!=b->first || a->size!=b->size) throw std::runtime_error("interval count mismatch");
            for (unsigned j=0;j<a->size;++j)
                if (a->edges[j]!=b->edges[j] || a->last[j]!=b->last[j])
                    throw std::runtime_error("changed interval mismatch");
            witnesses+=a->first;
            intervals+=a->size;
        }
        out<<s<<'\t'<<graph.n<<'\t'<<reached.size()<<'\t'<<witnesses
           <<'\t'<<intervals<<'\t'<<base.bytes()<<std::endl;
    }
    if (!out) throw std::runtime_error("failed to store verification");
}
}

int main(int argc,char** argv) {
    if (argc!=8) throw std::invalid_argument("peer_lookup N EDGES ROOTS WARM PRESSURE VERIFY TIMING");
    const auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream src(argv[3]);
    std::vector<Node> sources;
    for (Node s;src>>s;) sources.push_back(s);
    if (!src.eof() || sources.empty()) throw std::invalid_argument("invalid sources");
    std::sort(sources.begin(),sources.end());
    const Stream warm(argv[4]),pressure(argv[5]);
    const auto child=[&](auto run) {
        auto pid=fork();
        if (pid<0) throw std::runtime_error("fork failed");
        if (!pid) { run(); _exit(0); }
        int status=0;
        if (waitpid(pid,&status,0)!=pid || status) throw std::runtime_error("child failed");
    };
    child([&]{ verify(graph,sources,argv[6]); });
    std::ofstream(argv[7])<<"round\tmethod\tbuild_ns\tindex_B\tfirst_queries\tfirst_ns\thot_queries\thot_ns\n";
    for (int round=0;round<5;++round) for (int j=0;j<3;++j) {
        int method=(round+j)%3;
        child([&] {
            if (method==0) measure<RankRow>(graph,sources,warm,pressure,round,"direct-fixed",argv[7]);
            else if (method==1) measure<Inlined>(graph,sources,warm,pressure,round,"direct-inline",argv[7]);
            else measure<CheckedReplacement>(graph,sources,warm,pressure,round,"subtree-native",argv[7]);
        });
    }
}
