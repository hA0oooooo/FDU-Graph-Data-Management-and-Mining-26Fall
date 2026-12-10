#include "inline_records.hpp"
#include <iostream>

namespace {
using namespace failure_reach;
using Clock=std::chrono::steady_clock;

struct Profile {
    std::vector<uint8_t> first, count;
    uint64_t ball=0, singletons=0, intervals=0;
    explicit Profile(size_t n):first(n,unreachable),count(n) {}
};

// Shortest-path DAG predecessors precede their child in BFS order. All
// dominator paths have length at most cap, so walking to their LCA is bounded.
Profile predict(const Graph& graph,Node root,int cap) {
    Profile result(graph.n);
    std::vector<uint8_t> tree_depth(graph.n),several(graph.n);
    std::vector<Node> parent(graph.n),queue{root};
    result.first[root]=0;
    parent[root]=root;
    const auto lca=[&](Node a,Node b) {
        while (tree_depth[a]>tree_depth[b]) a=parent[a];
        while (tree_depth[b]>tree_depth[a]) b=parent[b];
        while (a!=b) { a=parent[a]; b=parent[b]; }
        return a;
    };
    const auto& adj=graph.side[1];
    for (size_t i=0;i<queue.size();++i) {
        const Node u=queue[i];
        if (u!=root) {
            tree_depth[u]=tree_depth[parent[u]]+1;
            result.count[u]=result.count[parent[u]]+!several[u];
        }
        result.singletons+=result.count[u]==1;
        result.intervals+=result.count[u];
        if (result.first[u]==cap) continue;
        for (Edge j=adj.offsets[u];j<adj.offsets[u+1];++j) {
            const Node v=adj.neighbors[j];
            if (result.first[v]==unreachable) {
                result.first[v]=result.first[u]+1;
                parent[v]=u;
                queue.push_back(v);
            } else if (result.first[v]==result.first[u]+1) {
                several[v]=1; // Parallel tight arcs are distinct failure IDs.
                parent[v]=lca(parent[v],u);
            }
        }
    }
    result.ball=queue.size();
    return result;
}

void verify_targets(const Graph& graph,const RankRow& reference,const Profile& p) {
    for (Node v=0;v<graph.n;++v) {
        auto* rec=reference.lookup(v);
        if (p.first[v]!=(rec?rec->first:unreachable) || p.count[v]!=(rec?rec->size:0))
            throw std::runtime_error("target profile differs from Direct-Rank");
    }
}
template<bool Inline,bool Fuse>
std::pair<size_t,size_t> verify_bytes(const Graph& g,const RankRow& ref,
                                      const Profile& p,size_t directory,size_t slots) {
    using Row=InlineRecordRow<Inline,Fuse>;
    const size_t width=Fuse && g.side[1].neighbors.size()<=(uint64_t{1}<<29) ? 4 : 5;
    const size_t control=sizeof(Row)+sizeof(Node);
    const size_t expected=control+directory+slots*8+width*(p.intervals-(Inline?p.singletons:0));
    const size_t actual=control+Row(ref).bytes();
    if (expected!=actual) throw std::runtime_error("predicted bytes differ from row capacities");
    return {expected,actual};
}

void source(const Graph& g,Node s,RankBuilder& builder) {
    if (s>=g.n) throw std::invalid_argument("source outside graph");
    std::array<int64_t,3> times{};
    Profile p(0);
    for (auto& ns:times) {
        p=Profile(0);
        const auto start=Clock::now();
        p=predict(g,s,max_hops);
        ns=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
    }
    const auto ref=builder.build(s,max_hops);
    verify_targets(g,ref,p);
    const bool sparse=RankRow::sparse(g.n,p.ball);
    const size_t directory=sparse ? 12*((size_t(g.n)+63)/64) : 0;
    const size_t slots=sparse ? p.ball : g.n;
    const auto cells={verify_bytes<false,false>(g,ref,p,directory,slots),
                      verify_bytes<false,true>(g,ref,p,directory,slots),
                      verify_bytes<true,false>(g,ref,p,directory,slots),
                      verify_bytes<true,true>(g,ref,p,directory,slots)};
    std::cout<<s<<'\t'<<g.n<<'\t'<<p.ball<<'\t'<<p.singletons<<'\t'<<p.intervals
             <<'\t'<<slots<<'\t'<<directory;
    for (auto ns:times) std::cout<<'\t'<<ns;
    for (auto [expected,actual]:cells) std::cout<<'\t'<<expected<<'\t'<<actual;
    std::cout<<'\n';
}

// Independent validation enumerates deleted arcs and counts distance increases.
uint64_t deletion_check(const Graph& g) {
    uint64_t checked=0;
    const auto& adj=g.side[1];
    const Edge no_failure=adj.neighbors.size();
    for (Node s=0;s<g.n;++s) {
        const auto distances=[&](Edge skipped) {
            std::vector<int> d(g.n,1000);
            std::vector<Node> queue{s};
            d[s]=0;
            for (size_t i=0;i<queue.size();++i) {
                Node u=queue[i];
                for (Edge e=adj.offsets[u];e<adj.offsets[u+1];++e) {
                    Node v=adj.neighbors[e];
                    if (e!=skipped && d[v]==1000) { d[v]=d[u]+1; queue.push_back(v); }
                }
            }
            return d;
        };
        const auto intact=distances(no_failure);
        std::vector<unsigned> mandatory(g.n);
        for (Edge e=0;e<no_failure;++e) {
            auto deleted=distances(e);
            for (Node v=0;v<g.n;++v) mandatory[v]+=deleted[v]>intact[v];
        }
        for (int cap=0;cap<=max_hops;++cap) {
            auto p=predict(g,s,cap);
            for (Node v=0;v<g.n;++v) {
                const bool reached=intact[v]<=cap;
                if (p.first[v]!=(reached?intact[v]:unreachable) ||
                    p.count[v]!=(reached?mandatory[v]:0))
                    throw std::runtime_error("profile differs from deletion BFS");
                ++checked;
            }
        }
    }
    return checked;
}
void self_test() {
    uint64_t checks=0;
    for (unsigned mask=0;mask<(1u<<12);++mask) {
        std::vector<std::pair<Node,Node>> edges;
        unsigned id=0;
        for (Node u=0;u<4;++u) for (Node v=0;v<4;++v) if (u!=v) {
            if (mask&(1u<<id)) edges.emplace_back(u,v);
            ++id;
        }
        checks+=deletion_check(Graph(4,edges));
    }
    checks+=deletion_check(Graph(9,{{0,1},{0,1},{1,1},{1,2},{1,3},{2,4},{3,4},
                                    {4,5},{5,6},{6,7},{7,8},{8,2}}));
    // Both graphs have the same shortest DAG but a different last hop for edge 1->4.
    Graph a(5,{{0,1},{0,2},{1,4},{2,3},{3,3}}), b(5,{{0,1},{0,2},{1,4},{2,3},{3,4}});
    auto pa=predict(a,0,6),pb=predict(b,0,6);
    auto ra=RankBuilder(a).build(0,6),rb=RankBuilder(b).build(0,6);
    Query q{0,4,3,0,0,2};
    if (pa.count!=pb.count || pa.first!=pb.first || ra.allows(q) || !rb.allows(q))
        throw std::runtime_error("same-shortest-DAG counterexample");
    std::cout<<"all_4vertex_graphs=4096 graph_source_target_caps="<<checks
             <<" parallel_and_cycle_fixture=1 equal_dag_distinct_last=1\n";
}
}

int main(int argc,char** argv) {
    if (argc==2 && std::string(argv[1])=="--check") { self_test(); return 0; }
    if (argc!=4) throw std::invalid_argument("certificate_profile N EDGES SOURCES");
    const auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream sources(argv[3]);
    if (!sources) throw std::invalid_argument("cannot open sources");
    RankBuilder builder(g);
    std::cout<<"source\ttargets_checked\tball\tsingletons\tintervals\tslots\tdirectory_B"
               "\tprofile_ns_1\tprofile_ns_2\tprofile_ns_3";
    for (auto name:{"pool_split","pool_fused","inline_split","inline_fused"})
        std::cout<<'\t'<<name<<"_pred_B\t"<<name<<"_actual_B";
    std::cout<<'\n';
    for (Node s;sources>>s;) source(g,s,builder);
    if (!sources.eof()) throw std::invalid_argument("invalid source file");
}
