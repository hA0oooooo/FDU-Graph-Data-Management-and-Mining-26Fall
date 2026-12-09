#include "../src/failure_reachability/rank.hpp"
#include <iostream>
#include <random>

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

void compare_layouts(const Graph& g,Node source,int cap,const CompactTable& truth,
                     RankBuilder& full,RankBuilder& dense,RankBuilder& dense_delta,RankBuilder& skip) {
    const auto sparse_full=full.build<false>(source,cap);
    const auto dense_full=dense.build<false,true>(source,cap);
    const auto dense_changes=dense_delta.build<true,true>(source,cap);
    const auto empty=skip.build<true,false,true>(source,cap);
    for (const RankRow* candidate : {&sparse_full,&dense_full,&dense_changes,&empty}) {
        for (Node v=0; v<g.n; ++v) {
            const auto* actual=candidate->lookup(v);
            const auto& expected=truth.rows[v];
            assert(bool(actual)==(expected.first!=unreachable));
            if (!actual) continue;
            assert(actual->first==expected.first);
            for (int k=0; k<=cap; ++k) assert(equivalent(actual->at(k),expected.at(k)));
        }
    }
}

void check_query_contract() {
    Graph graph(3,{{0,1}});
    RankBuilder builder(graph);
    auto rejects = [](auto call) {
        try { call(); } catch (const std::out_of_range&) { return true; }
        return false;
    };
    assert(rejects([&] { builder.build(3,2); }));
    assert(rejects([&] { builder.build(0,-1); }));
    assert(rejects([&] { builder.build(0,7); }));
    for (int cap : {0,1,2,4,6}) {
        auto row=builder.build(0,cap);
        assert(row.allows({0,0,0,0,1,0}));
        assert(!row.allows({0,1,cap,0,1,0}));
        assert(!row.allows({0,2,cap,0,1,0}));
        assert(rejects([&] { row.allows({0,1,cap+1,0,1,0}); }));
        assert(rejects([&] { row.allows({0,1,-1,0,1,0}); }));
        assert(rejects([&] { row.allows({1,1,0,0,1,0}); }));
        assert(rejects([&] { row.allows({0,3,0,0,1,0}); }));
        assert(rejects([&] { row.allows({0,1,0,0,1,1}); }));
    }
}

int main() {
    check_query_contract();
    // Two equal witnesses to 3, and a later bypass for the direct link to 5.
    const std::vector<std::pair<Node,Node>> bypass{
        {0,1},{0,2},{0,5},{1,3},{2,3},{3,4},{4,5}
    };
    Graph bounded(6,bypass);
    RankBuilder limits(bounded), full_limits(bounded), dense_limits(bounded),
        dense_changes(bounded), empty_limits(bounded);
    for (int cap=0; cap<=max_hops; ++cap) {
        const auto direct=limits.build(0,cap);
        compare_layouts(bounded,0,cap,milestones(bounded,0,cap,true),
            full_limits,dense_limits,dense_changes,empty_limits);
        for (Edge edge=0; edge<bypass.size(); ++edge) {
            auto [u,v]=bypass[edge];
            const auto expected=distances<6>(bypass,0,edge);
            for (Node t=0; t<bounded.n; ++t)
                for (int k=0; k<=cap; ++k)
                    assert(direct.allows({0,t,k,u,v,edge})==(expected[t]>=0 && expected[t]<=k));
        }
    }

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
        RankBuilder rank(g), full(g), dense(g), dense_delta(g), skip(g);
        for (Node s = 0; s < n; ++s) {
            const auto truth = propagate(g,s,max_hops,SWEEP);
            assert(equal(truth,propagate(g,s,max_hops,CHANGES)));
            assert(equal(truth,propagate(g,s,max_hops,SKIP_EMPTY)));
            assert(equal(truth,repair(g,Tree(g,s,max_hops),max_hops)));
            const auto direct = rank.build(s,max_hops);
            const auto compact = milestones(g,s,max_hops,true);
            assert(equal(compact,milestones(g,s,max_hops,false)));
            compare_layouts(g,s,max_hops,compact,full,dense,dense_delta,skip);
            assert(equal(compact,repair<CompactTable>(g,Tree(g,s,max_hops),max_hops)));
            for (Node v = 0; v < n; ++v)
                for (int k = 0; k <= max_hops; ++k)
                    assert(equivalent(compact.rows[v].at(k),truth.at(v,k)));
            khop::Search ordinary(g);
            for (Node v = 0; v < n; ++v)
                for (int k = 0; k <= max_hops; ++k)
                    assert(compact.allows(v,std::numeric_limits<Edge>::max(),k)
                        == ordinary.run({s,v,k,-1}).yes);
            for (Edge e=0; e<edges.size(); ++e) {
                auto [failed_s,failed_t] = edges[e];
                const auto d=distances<n>(edges,s,e);
                for (Node t = 0; t < n; ++t) for (int k = 0; k <= max_hops; ++k) {
                    bool expected = d[t] >= 0 && d[t] <= k;
                    assert(expected == truth.at(t,k).allows(e));
                    assert(expected == direct.allows({s,t,k,failed_s,failed_t,e}));
                    assert(expected == search.run({s,t,k,failed_s,failed_t,e},true));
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
            for (Edge e = 0; e < blocks.side[1].neighbors.size(); ++e) {
                assert(compact.allows({source,v,k,0,0,e}) == expected.allows(v,e,k));
            }
        }
    }
    std::cout << checked << " exhaustive edge-failure queries\n";
    check_frontier_bound();
}
