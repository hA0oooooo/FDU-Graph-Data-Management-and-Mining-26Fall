#include "../src/failure_reachability/rank.hpp"
#include <iostream>
#include <random>
#include "../src/baselines/failure/es_tree.hpp"

using namespace failure_reach;

template<size_t N>
std::array<int,N> distances(const std::vector<std::pair<Node,Node>>& edges,Node source,
                            size_t failed) {
    std::array<int,N> distance;
    distance.fill(-1);
    distance[source]=0;
    std::vector<Node> queue{source};
    for (size_t i=0; i<queue.size(); ++i) {
        Node u=queue[i];
        for (size_t e=0; e<edges.size(); ++e) {
            auto [from,to]=edges[e];
            if (from!=u || e==failed || distance[to]>=0) continue;
            distance[to]=distance[u]+1;
            queue.push_back(to);
        }
    }
    return distance;
}

void check_frontier_bound() {
    constexpr Node n=4;
    std::vector<std::pair<Node,Node>> arcs;
    for (Node u=0; u<n; ++u)
        for (Node v=0; v<n; ++v)
            if (u!=v) arcs.emplace_back(u,v);
    const unsigned graph_count=1u<<arcs.size();
    size_t queries=0;
    for (unsigned mask=0; mask<graph_count; ++mask) {
        std::vector<std::pair<Node,Node>> edges;
        for (size_t bit=0; bit<arcs.size(); ++bit)
            if (mask&(1u<<bit)) edges.push_back(arcs[bit]);
        const Graph graph(n,edges);
        RankBuilder builder(graph);
        for (Node s=0; s<n; ++s) {
            const auto index=builder.build(s,max_hops);
            const auto original=distances<n>(edges,s,edges.size());
            const auto changes=propagate(graph,s,max_hops,CHANGES);
            Count bound=0;
            for (Node t=0; t<n; ++t) {
                const int d=original[t];
                if (d>=0 && d<max_hops) {
                    const int activations=std::min(max_hops-d,1+changes.at(t,d).size);
                    bound+=graph.side[1].degree(t)*activations;
                }
            }
            assert(changes.scans<=bound);
            for (Edge failed=0; failed<edges.size(); ++failed) {
                const auto after=distances<n>(edges,s,failed);
                auto [u,v]=edges[failed];
                for (Node t=0; t<n; ++t) {
                    for (int k=0; k<=max_hops; ++k) {
                        const bool expected=after[t]>=0 && after[t]<=k;
                        const Query query{s,t,k,u,v,failed};
                        assert(expected==index.allows(query));
                        ++queries;
                    }
                }
            }
        }
    }
    std::cout<<graph_count*n<<" source-level frontier bounds, "
             <<queries<<" four-vertex fault queries\n";
}

int main() {
    std::mt19937 rng(359);
    size_t checked = 0;
    for (unsigned sample = 0; sample < 100; ++sample) {
        constexpr Node n = 8;
        std::vector<std::pair<Node,Node>> edges{{0,1},{1,2},{2,0},{3,3}};
        for (Node u = 0; u < n-1; ++u) for (Node v = 0; v < n-1; ++v)
            if (rng()%100 < sample) edges.emplace_back(u,v);
        std::sort(edges.begin(),edges.end());
        edges.erase(std::unique(edges.begin(),edges.end()),edges.end());
        Graph g(n,edges);
        Search search(g);
        RankBuilder rank(g);
        for (Node s = 0; s < n; ++s) {
            const auto truth = propagate(g,s,max_hops,SWEEP);
            assert(equal(truth,propagate(g,s,max_hops,CHANGES)));
            assert(equal(truth,propagate(g,s,max_hops,SKIP_EMPTY)));
            assert(equal(truth,repair(g,Tree(g,s,max_hops),max_hops)));
            const auto direct = rank.build(s,max_hops);
            const auto compact = milestones(g,s,max_hops,true);
            assert(equal(compact,milestones(g,s,max_hops,false)));
            assert(equal(compact,repair<CompactTable>(g,Tree(g,s,max_hops),max_hops)));
            for (Node v = 0; v < n; ++v)
                for (int k = 0; k <= max_hops; ++k)
                    assert(equivalent(compact.rows[v].at(k),truth.at(v,k)));
            khop::Search ordinary(g);
            for (Node v = 0; v < n; ++v)
                for (int k = 0; k <= max_hops; ++k)
                    assert(compact.allows(v,std::numeric_limits<Edge>::max(),k)
                        == ordinary.run({s,v,k,-1}).yes);
            fault_baseline::BoundedESTree es(g,s,max_hops);
            // Revisit previous failures after intervening deletions and restores.
            for (size_t event=0; event<edges.size()*2; ++event) {
                Edge e=event<edges.size() ? event : edges.size()*2-1-event;
                auto [failed_s,failed_t] = edges[e];
                es.exclude(failed_s,failed_t,e);
                const auto d=distances<n>(edges,s,e);
                for (Node t = 0; t < n; ++t) for (int k = 0; k <= max_hops; ++k) {
                    bool expected = d[t] >= 0 && d[t] <= k;
                    assert(expected == truth.at(t,k).allows(e));
                    assert(expected == direct.allows({s,t,k,failed_s,failed_t,e}));
                    assert(expected == search.run({s,t,k,failed_s,failed_t,e},true));
                    assert(expected == (es.distance(t)<=unsigned(k)));
                    ++checked;
                }
            }
        }
    }
    // Cross bit 63, the next group, and a partial final group. Reuse the builder.
    Graph blocks(130,{{0,63},{0,65},{63,64},{64,129},{65,129},{129,1}});
    RankBuilder sparse(blocks);
    for (Node source : {0u,129u,0u}) {
        auto expected = milestones(blocks,source,max_hops,true);
        auto compact = sparse.build(source,max_hops);
        assert(!compact.masks.empty());
        for (Node v = 0; v < blocks.n; ++v) for (int k = 0; k <= max_hops; ++k) {
            for (Edge e = 0; e <= blocks.side[1].neighbors.size(); ++e) {
                assert(compact.allows({source,v,k,0,0,e}) == expected.allows(v,e,k));
            }
        }
    }
    std::cout << checked << " exhaustive edge-failure queries\n";
    check_frontier_bound();
}
