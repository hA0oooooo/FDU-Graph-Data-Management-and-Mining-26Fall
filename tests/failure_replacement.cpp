#include "../src/baselines/failure/replacement.hpp"

#include <iostream>
#include <random>

using namespace fault_baseline;

int main() {
    std::mt19937 rng(9321);
    size_t checked=0;
    for (unsigned sample=0;sample<160;++sample) {
        Node n=7+sample%25;
        std::vector<std::pair<Node,Node>> edges;
        for (Node u=0;u<n;++u) {
            for (Node v=0;v<n;++v) {
                if (rng()%100 < sample%24) edges.emplace_back(u,v);
            }
            // Vary the shape and ensure tests include long thin and branching trees.
            if (u+1<n && sample%4==0) edges.emplace_back(u,u+1);
            if (u && sample%4==1) edges.emplace_back((u-1)/2,u);
            if (u && sample%4==2) edges.emplace_back(0,u);
        }
        std::sort(edges.begin(),edges.end());
        edges.erase(std::unique(edges.begin(),edges.end()),edges.end());
        Graph g(n,edges);
        const auto& out=g.side[1];
        for (Node s=0;s<n;++s) {
            auto one=ShortSeparatorSSRP(g,s).build();
            auto two=NearTailDSO(g,s).build();
            for (Edge fail=0;fail<=edges.size();++fail) {
                std::vector<Depth> truth(n,infinity);
                truth[s]=0;
                std::vector<Node> queue{s};
                for (size_t i=0;i<queue.size();++i) {
                    Node v=queue[i];
                    if (truth[v]==max_hops) break;
                    for (Edge e=out.offsets[v];e<out.offsets[v+1];++e) {
                        Node w=out.neighbors[e];
                        if (e==fail || truth[w]!=infinity) continue;
                        truth[w]=truth[v]+1;
                        queue.push_back(w);
                    }
                }
                for (Node t=0;t<n;++t) for (int k=0;k<=max_hops;++k) {
                    Query query{s,t,k,absent,absent,fail};
                    const bool expected=truth[t]<=k;
                    if (one.allows(query)!=expected || two.allows(query)!=expected) {
                        std::cerr<<"case "<<sample<<" source "<<s<<" target "<<t
                                 <<" threshold "<<k<<" failed "<<fail<<" true "<<expected
                                 <<" separator "<<one.allows(query)<<" DSO "<<two.allows(query)<<'\n';
                        return 1;
                    }
                    ++checked;
                }
            }
        }
    }
    std::cout<<checked<<" exact fault decisions checked on 160 graphs\n";
}
