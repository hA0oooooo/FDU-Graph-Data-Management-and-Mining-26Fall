#include "../src/failure_reachability/shared_scan.hpp"
#include <iostream>
#include <random>

using namespace failure_reach;

ConstructStats check(const Graph& graph,const std::vector<Node>& roots,int cap) {
    SharedBuilder batch(graph);
    ConstructStats measured{},separate{};
    auto rows=batch.build(roots,cap,&measured);
    auto solo=batch.build(roots,cap,&separate,false);
    RankBuilder ref(graph);
    RankBuildStats stats;
    for (size_t i=0;i<roots.size();++i) {
        const auto expected=ref.build<true,false,false,true>(roots[i],cap,&stats);
        for (auto* got:{&rows[i],&solo[i]}) {
            assert(got->source==roots[i] && got->cap==cap && got->bytes()==expected.bytes());
            for (Node v=0;v<graph.n;++v) {
                const auto* a=got->lookup(v);
                const auto* b=expected.lookup(v);
                assert(bool(a)==bool(b));
                if (!a) continue;
                assert(a->first==b->first && a->size==b->size);
                for (int j=0;j<a->size;++j)
                    assert(a->last[j]==b->last[j] && a->edges[j]==b->edges[j]);
            }
        }
    }
    assert(separate.scans==stats.scans && measured.extra==stats.scans);
    assert(measured.scans<=measured.extra && measured.primary<=measured.secondary);
    assert(measured.primary==separate.primary && measured.secondary==separate.secondary);
    return measured;
}

int main() {
    check(Graph(0,{}),{},0);
    const Graph joined(7,{{0,2},{1,2},{2,3},{2,4},{2,5},{5,6}});
    auto a=check(joined,{0,1},3);
    assert(a.scans==6 && a.extra==10 && a.primary==4 && a.secondary==6);
    auto b=check(Graph(6,{{0,2},{1,3},{2,4},{3,5}}),{0,1},3);
    assert(b.scans==4 && b.extra==4 && !b.primary);
    auto c=check(joined,std::vector<Node>(8,0),3);
    assert(c.scans==5 && c.extra==40 && c.primary==c.secondary);
    // u=2 drops a required edge while retaining its old snapshot for the current hop.
    check(Graph(6,{{0,2},{0,1},{1,2},{2,3},{2,4},{4,3},{3,5}}),{0,1,2,0},6);
    std::mt19937 gen(61440);
    for(int t=0;t<500;++t) {
        Node n=1+gen()%45;
        std::vector<std::pair<Node,Node>> edges;
        for(unsigned m=gen()%(6*n);m;--m) edges.emplace_back(gen()%n,gen()%n);
        Graph g(n,edges);
        std::vector<Node> roots(1+gen()%8);
        for (Node& u:roots) u=gen()%n;
        for (int h=0;h<=6;++h) check(g,roots,h);
    }
    std::cout<<"shared scan: disjoint, merged frontiers, repeats and 500 multigraphs pass\n";
}
