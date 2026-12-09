#include "../src/failure_reachability/variable_records.hpp"
#include <iostream>

using namespace failure_reach;

size_t check(const Graph& graph,Node source,int cap) {
    RankBuilder builder(graph);
    const auto baseline=builder.build(source,cap);
    const VariableRecordRow candidate(baseline);
    for (Node v=0;v<graph.n;++v) {
        const auto expected=baseline.lookup(v);
        const auto actual=candidate.record(v);
        assert(bool(expected)==(actual.first!=unreachable));
        if (expected) {
            assert(expected->first==actual.first && expected->size==actual.size);
            assert(expected->edges==actual.edges && expected->last==actual.last);
        }
    }

    const auto& adj=graph.side[1];
    size_t checks=0;
    for (Edge failed=0;failed<adj.neighbors.size();++failed) {
        std::vector<int> distance(graph.n,-1);
        std::vector<Node> frontier{source};
        distance[source]=0;
        for (size_t i=0;i<frontier.size();++i) {
            const Node u=frontier[i];
            if (distance[u]==cap) break;
            for (Edge e=adj.offsets[u];e<adj.offsets[u+1];++e) {
                if (e==failed || distance[adj.neighbors[e]]>=0) continue;
                const Node v=adj.neighbors[e];
                distance[v]=distance[u]+1;
                frontier.push_back(v);
            }
        }
        for (Node target=0;target<graph.n;++target) {
            for (int k=0;k<=cap;++k) {
                const Query q{source,target,k,0,0,failed};
                const bool expected=distance[target]>=0 && distance[target]<=k;
                assert(candidate.allows(q)==expected);
                assert(baseline.allows(q)==expected);
                ++checks;
            }
        }
    }
    const std::array<Query,5> invalid{{
        {source,source,-1,0,0,0},
        {source,source,cap+1,0,0,0},
        {graph.n,source,0,0,0,0},
        {source,graph.n,0,0,0,0},
        {source,source,0,0,0,Edge(adj.neighbors.size())},
    }};
    for (const auto& q : invalid) {
        bool caught=false;
        try { (void)candidate.allows(q); }
        catch (const std::out_of_range&) { caught=true; }
        assert(caught);
    }
    return checks;
}

int main() {
    // A reachable empty record, an unreachable target, shrinking witnesses,
    // self-loop and parallel edge, and directories crossing 64-bit words.
    const Graph sparse(145,{{0,1},{0,2},{0,2},{1,1},{1,3},{2,3},{3,63},
                             {63,64},{64,127},{127,128},{128,144}});
    std::vector<std::pair<Node,Node>> edges;
    for (Node v=1;v<24;++v) edges.emplace_back(0,v);
    edges.emplace_back(2,3);
    const Graph dense(24,edges);
    const Graph chain(8,{{0,1},{1,2},{2,3},{3,4},{4,5},{5,6},{6,7}});
    const Graph empty(3,{});
    std::cout<<check(sparse,0,6)+check(dense,0,2)+check(chain,0,6)+check(empty,0,0)
             <<" independent answers, plus all records and domain checks\n";
}
