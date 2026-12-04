#include "../src/radius/hotspot_training.hpp"
#include "../src/radius/frontier.hpp"
#include <cassert>
#include <random>

using namespace khop;

int main() {
    std::mt19937 random(9128);
    Count jumps=0, fallbacks=0;
    for (int trial=0;trial<250;++trial) {
        constexpr Node n=12;
        std::vector<std::pair<Node,Node>> edges;
        std::array<std::array<int,n>,n> distance;
        for (Node u=0;u<n;++u) for (Node v=0;v<n;++v) {
            const bool edge=random()%100<unsigned(8+trial%35);
            if (edge) edges.emplace_back(u,v);
            distance[u][v]=u==v?0:edge?1:100;
        }
        for (Node m=0;m<n;++m) for (Node u=0;u<n;++u) for (Node v=0;v<n;++v)
            distance[u][v]=std::min(distance[u][v],distance[u][m]+distance[m][v]);
        Graph graph(n,edges);
        std::vector<Node> roots(n);
        std::iota(roots.begin(),roots.end(),0);
        Config config(2*n);
        for (auto& radius:config) radius=random()%4;
        HotIndex index(profiles(graph,roots,config),config,roots,n);
        Search search(graph);
        FrontierSearch off(graph,index,search,false), on(graph,index,search,true),
                       capped(graph,index,search,true,2);
        FrontierStats stats;
        for (Node s=0;s<n;++s) for (Node t=0;t<n;++t) for (int k=0;k<=7;++k) {
            const Query q{s,t,k,distance[s][t]};
            const bool expected=distance[s][t]<=k;
            assert(off.query(q).yes==expected);
            assert(on.query(q,&stats).yes==expected);
            assert(capped.query(q,&stats).yes==expected);
        }
        jumps+=stats.jumps;
        fallbacks+=stats.fallbacks;
    }
    assert(jumps>0 && fallbacks>0);
}
