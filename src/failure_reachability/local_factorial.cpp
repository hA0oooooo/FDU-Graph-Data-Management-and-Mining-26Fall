#include "sparse_build.hpp"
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
using Clock=std::chrono::steady_clock;
constexpr size_t method_count=3, variants=6, rounds=5, requests=48;
constexpr std::array names{"direct","support","subtree"};

uint64_t ns(Clock::duration time) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(time).count();
}
long peak_kib() {
    rusage result{};
    if (getrusage(RUSAGE_SELF,&result)) throw std::runtime_error("getrusage");
    return result.ru_maxrss;
}
template<class Action>
void isolated(Action action) {
    std::cout.flush();
    const auto pid=fork();
    if (pid<0) throw std::runtime_error("fork");
    if (!pid) {
        action();
        std::cout.flush();
        _exit(std::cout ? 0 : 1);
    }
    int status=0;
    if (waitpid(pid,&status,0)!=pid || status) throw std::runtime_error("experiment child");
}

struct Stages {
    uint64_t front=0, native=0, encode=0, cleanup=0;
    uint64_t reached=0;
    SparseBuildStats probe;
    const char* route="global";
};

// Native construction includes builder allocation. For Direct-Rank, its
// internal sorting/encoding and workspace reset are charged separately in the
// diagnostic round. All configurations finish with the identical global row.
template<bool Diagnose>
RankRow build_on(const Graph& g,Node s,size_t algorithm,Stages& stages) {
    if (algorithm==0) {
        if constexpr (!Diagnose) return RankBuilder(g).build(s,max_hops);
        RankBuildStats stat;
        const auto start=Clock::now();
        RankBuilder builder(g);
        auto row=builder.build<true,false,false,true>(s,max_hops,&stat);
        const auto all=ns(Clock::now()-start);
        stages.encode+=ns(stat.sort+stat.encode);
        stages.native+=all-ns(stat.sort+stat.encode+stat.reset);
        stages.reached=stat.reached;
        return row;
    }
    Clock::time_point start;
    if constexpr (Diagnose) start=Clock::now();
    std::vector<Node> reached;
    auto table=algorithm==1 ? fault_baseline::SupportRepair(g,s).build(&reached)
                            : fault_baseline::SubtreeSSRP(g,s).build(&reached);
    if constexpr (Diagnose) {
        stages.native+=ns(Clock::now()-start);
        stages.reached=reached.size();
        start=Clock::now();
    }
    auto row=encode_replacements(g,s,table,reached);
    if constexpr (Diagnose) stages.encode+=ns(Clock::now()-start);
    return row;
}

template<bool Diagnose>
RankRow build(const Graph& g,Node s,size_t variant,Stages& stages) {
    const auto algorithm=variant%method_count;
    if (variant<method_count) return build_on<Diagnose>(g,s,algorithm,stages);
    stages.route="fallback";
    Clock::time_point start;
    if constexpr (Diagnose) start=Clock::now();
    auto ball=g.n>=sparse_build_min_nodes
        ? sparse_build_detail::bounded_ball(g,s,max_hops,Diagnose ? &stages.probe : nullptr) : std::nullopt;
    if (ball) {
        stages.route="local";
        const Graph local(Node(ball->original_vertex.size()),ball->edges);
        if constexpr (Diagnose) stages.front=ns(Clock::now()-start);
        auto row=build_on<Diagnose>(local,0,algorithm,stages);
        if constexpr (Diagnose) start=Clock::now();
        std::sort(ball->original_vertex.begin(),ball->original_vertex.end());
        auto result=RankRow(g,s,max_hops,ball->original_vertex,[&](Node original) {
            auto record=*row.lookup(ball->local_id.at(original));
            for (int i=0;i<record.size;++i) record.edges[i]=ball->original_edge[record.edges[i]];
            return record;
        });
        if constexpr (Diagnose) stages.encode+=ns(Clock::now()-start);
        return result;
    }
    if constexpr (Diagnose) stages.front=ns(Clock::now()-start);
    return build_on<Diagnose>(g,s,algorithm,stages);
}

void same_row(const RankRow& a,const RankRow& b) {
    if (a.nodes!=b.nodes || a.source!=b.source || a.cap!=b.cap || a.edge_count!=b.edge_count ||
        a.masks!=b.masks || a.prefix!=b.prefix || a.values.size()!=b.values.size() ||
        a.packed.rows.size()!=b.packed.rows.size() || a.bytes()!=b.bytes())
        throw std::runtime_error("row directory or byte mismatch");
    for (Node v=0;v<a.nodes;++v) {
        const auto* x=a.lookup(v);
        const auto* y=b.lookup(v);
        if (bool(x)!=bool(y) || (x && (x->first!=y->first || x->size!=y->size ||
            !std::equal(x->edges.begin(),x->edges.begin()+x->size,y->edges.begin()) ||
            !std::equal(x->last.begin(),x->last.begin()+x->size,y->last.begin()))))
            throw std::runtime_error("certificate mismatch");
    }
}

struct Request { Query query; bool truth; };

void oracle_stream(const Graph& g,Node s,const std::string& path) {
    const Tree tree(g,s,max_hops);
    Search bfs(g);
    const auto& adj=g.side[1];
    std::mt19937 rng(512421+s);
    std::ofstream file(path);
    for (size_t j=0;j<requests;++j) {
        Edge e=rng()%adj.neighbors.size();
        Node target=rng()%g.n;
        int k=j%(max_hops+1);
        if (j%2 && tree.queue.size()>1) {
            target=tree.queue[1+rng()%(tree.queue.size()-1)];
            Node v=target;
            for (int back=rng()%tree.distance[target];back>0;--back) v=tree.parent[v];
            e=tree.link[v];
            k=std::min(max_hops,tree.distance[target]+int(j%3));
        }
        if (j%12==0) target=s;
        const Node tail=std::upper_bound(adj.offsets.begin(),adj.offsets.end(),e)-adj.offsets.begin()-1;
        Query q{s,target,k,tail,adj.neighbors[e],e};
        file<<q.s<<' '<<q.t<<' '<<q.k<<' '<<q.u<<' '<<q.v<<' '<<q.failed<<' '<<bfs.run(q,false)<<'\n';
    }
    file.close();
    if (!file) throw std::runtime_error("oracle write");
}

void verify(const RankRow& row,const std::vector<Request>& stream) {
    for (const auto& request:stream)
        if (row.allows(request.query)!=request.truth) throw std::runtime_error("oracle mismatch");
}

void measure(const Graph& g,Node s,const std::string& path) {
    isolated([&]{ oracle_stream(g,s,path); });
    std::vector<Request> stream;
    std::ifstream input(path);
    for (Request r;input>>r.query.s>>r.query.t>>r.query.k>>r.query.u>>r.query.v>>r.query.failed>>r.truth;)
        stream.push_back(r);
    if (!input.eof() || stream.size()!=requests) throw std::runtime_error("oracle read");
    isolated([&]{
        const auto reference=RankBuilder(g).build(s,max_hops);
        for (size_t variant=0;variant<variants;++variant) {
            Stages diag;
            auto row=build<false>(g,s,variant,diag);
            same_row(reference,row);
            verify(row,stream);
        }
    });

    auto run=[&]<bool Diagnose>(size_t variant,int round,int order) {
        isolated([&]{
            Stages stages;
            const auto initial=peak_kib();
            const auto start=Clock::now();
            auto row=build<Diagnose>(g,s,variant,stages);
            const auto elapsed=ns(Clock::now()-start);
            const auto peak=peak_kib();
            verify(row,stream);
            if constexpr (Diagnose)
                stages.cleanup=elapsed-stages.front-stages.native-stages.encode;
            std::cout<<s<<'\t'<<round<<'\t'<<order<<'\t'<<names[variant%method_count]<<'\t'
                     <<(variant<method_count?"global":"bounded")<<'\t'<<stages.route<<'\t'
                     <<elapsed<<'\t'<<stages.front<<'\t'<<stages.native<<'\t'<<stages.encode<<'\t'<<stages.cleanup<<'\t'
                     <<initial<<'\t'<<peak<<'\t'<<row.bytes()+sizeof(RankRow)+sizeof(Node)<<'\t'
                     <<stages.reached<<'\t'<<stages.probe.probe_edges<<'\t'
                     <<stages.probe.local_vertices<<'\t'<<stream.size()<<'\n';
        });
    };
    for (size_t variant=0;variant<variants;++variant)
        run.operator()<true>(variant,-1,variant);
    for (size_t round=0;round<rounds;++round)
        for (size_t order=0;order<variants;++order)
            run.operator()<false>((s%variants+round+order)%variants,round,order);
}
}

int main(int argc,char** argv) {
    if (argc<5) throw std::invalid_argument("local_factorial N EDGES QUERY_CACHE SOURCE...");
    const auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::cout<<"source\tround\torder\talgorithm\tworkspace\troute\tbuild_ns\tfront_ns\tnative_ns\tencode_ns\t"
               "cleanup_other_ns\tinitial_rss_KiB\tpeak_rss_KiB\tindex_B\treached\tprobe_arcs\tprobe_vertices\toracle_positions\n";
    for (int i=4;i<argc;++i) {
        Node source=std::stoul(argv[i]);
        measure(graph,source,std::string(argv[3])+"/"+std::to_string(source)+".tsv");
    }
}
