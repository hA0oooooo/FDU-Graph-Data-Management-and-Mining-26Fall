#include "../src/failure_reachability/sparse_build.hpp"
#include <cassert>
#include <iostream>

using namespace failure_reach;

size_t check(const Graph& g,Node root,int cap,bool expect_local,size_t probe_edges) {
    SparseBuildStats stats;
    const auto candidate = build_sparse_rank(g,root,cap,&stats);
    const auto direct = RankBuilder(g).build(root,cap);
    assert(stats.local==expect_local && stats.probe_edges==probe_edges);
    assert(stats.probe_edges<=sparse_build_arc_budget);
    assert(candidate.bytes()==direct.bytes());
    assert(candidate.masks==direct.masks && candidate.prefix==direct.prefix);
    std::vector<Node> targets;
    for (Node v=0; v<g.n; ++v) {
        const auto* a=direct.lookup(v);
        const auto* b=candidate.lookup(v);
        assert(bool(a)==bool(b));
        if (a) {
            assert(a->first==b->first && a->size==b->size);
            assert(a->edges==b->edges && a->last==b->last);
            targets.push_back(v);
        }
    }
    // Add a target outside the ball when available.
    for (Node v=g.n; v>0; --v) if (!candidate.lookup(v-1)) {
        targets.push_back(v-1);
        break;
    }
    size_t checked=0;
    const auto& adj=g.side[1];
    for (Edge fault=0; fault<adj.neighbors.size(); ++fault) {
        std::vector<int> dist(g.n,-1);
        std::vector<Node> visits{root};
        dist[root]=0;
        for (size_t pos=0; pos<visits.size(); ++pos) {
            Node u=visits[pos];
            if (dist[u]==cap) break;
            for (Edge e=adj.offsets[u]; e<adj.offsets[u+1]; ++e) {
                Node v=adj.neighbors[e];
                if (e==fault || dist[v]>=0) continue;
                visits.push_back(v);
                dist[v]=dist[u]+1;
            }
        }
        for (Node target:targets) for (int k=0;k<=cap;++k) {
            Query q{root,target,k,0,0,fault};
            assert(candidate.allows(q)==(dist[target]>=0 && dist[target]<=k));
            ++checked;
        }
    }
    return checked;
}

int main() {
    constexpr Node n=sparse_build_min_nodes;
    // Local IDs, global vertex order, and the original edge IDs all differ.
    // The source ball includes a cycle, parallel arcs, a self-loop and a detour.
    std::vector<std::pair<Node,Node>> edges{{12,127},{63000,63},{3,5},{63000,64},
        {63,127},{64,127},{64,127},{127,65},{65,63000},{65,65},{65,4096},
        {4096,8},{8,19},{19,42},{63000,127}};
    const Graph g(n,edges);
    size_t total=check(g,63000,0,true,0)+check(g,0,6,true,0);
    for (int cap=1;cap<=6;++cap) {
        const Tree tree(g,63000,cap);
        total+=check(g,63000,cap,true,tree.scans);
    }
    total+=check(Graph(n-1,edges),63000,6,false,0);
    edges.clear();
    edges.emplace_back(400,62);
    for (Node v=0;v<255;++v) edges.emplace_back(62,1024+v);
    total+=check(Graph(n,edges),400,6,true,256);
    edges.emplace_back(62,900);
    total+=check(Graph(n,edges),400,6,false,1);
    total+=check(Graph(n,edges),400,1,true,1);
    edges.emplace_back(62,901);
    total+=check(Graph(n,edges),62,6,false,0);
    std::cout<<total<<" independent deleted-edge answers, all row records and dispatch boundaries\n";
}
