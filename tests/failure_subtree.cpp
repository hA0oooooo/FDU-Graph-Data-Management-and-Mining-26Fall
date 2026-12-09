#include "../src/baselines/failure/subtree.hpp"

#include <iostream>
#include <random>

using fault_baseline::SubtreeSSRP;
using failure_reach::Edge;
using failure_reach::Graph;
using failure_reach::Node;
using failure_reach::Query;
using failure_reach::max_hops;

namespace {

std::vector<int> deleted_distances(const Graph& graph, Node source, Edge failed) {
    const auto& outgoing=graph.side[1];
    std::vector<int> distance(graph.n,-1);
    std::vector<Node> queue{source};
    distance[source]=0;
    for (size_t i=0;i<queue.size();++i) {
        const Node from=queue[i];
        if (distance[from]==max_hops) continue;
        for (Edge e=outgoing.offsets[from];e<outgoing.offsets[from+1];++e) {
            const Node to=outgoing.neighbors[e];
            if (e==failed || distance[to]>=0) continue;
            distance[to]=distance[from]+1;
            queue.push_back(to);
        }
    }
    return distance;
}

uint64_t check_graph(Node n, const std::vector<std::pair<Node,Node>>& edges) {
    const Graph graph(n,edges);
    const auto& outgoing=graph.side[1];
    uint64_t checked=0;
    for (Node source=0;source<n;++source) {
        std::vector<Node> reached;
        const auto index=SubtreeSSRP(graph,source).build(&reached);
        const auto original=deleted_distances(graph,source,fault_baseline::absent);
        std::vector<unsigned char> in_ball(n);
        for (Node v:reached) {
            if (original[v]<0 || in_ball[v]++)
                throw std::runtime_error("reached output does not match the source ball");
        }
        for (Node v=0;v<n;++v) {
            const Node rank=index.rank[v];
            if ((original[v]>=0)!=bool(in_ball[v]) ||
                (original[v]>=0)!=(rank!=fault_baseline::absent) ||
                (rank!=fault_baseline::absent && index.rows[rank].original!=original[v]))
                throw std::runtime_error("original distances or ranks do not match");
        }

        for (Node from=0;from<n;++from) {
            for (Edge failed=outgoing.offsets[from];failed<outgoing.offsets[from+1];++failed) {
                const Node to=outgoing.neighbors[failed];
                const auto expected=deleted_distances(graph,source,failed);
                for (Node target=0;target<n;++target) {
                    for (int k=0;k<=max_hops;++k) {
                        const Query query{source,target,k,from,to,failed};
                        const bool truth=expected[target]>=0 && expected[target]<=k;
                        if (index.allows(query)!=truth) {
                            std::cerr<<"n="<<n<<" edges="<<edges.size()<<" source="<<source
                                     <<" target="<<target<<" k="<<k<<" failed="<<failed<<
                                       " ("<<from<<','<<to<<") expected="<<truth<<'\n';
                            throw std::runtime_error("subtree index differs from deleted BFS");
                        }
                        ++checked;
                    }
                }
            }
        }
    }
    return checked;
}

}

int main() {
    // Reach H exactly after a one-hop detour, and fall outside H one step later.
    uint64_t checked=check_graph(9,{{0,1},{1,2},{2,3},{3,4},{4,5},{5,6},{6,7},
                                   {0,8},{8,1},{2,1},{6,0},{8,8}});
    // Equal shortest predecessor, sibling arcs, self-loop, and parallel arcs.
    checked+=check_graph(7,{{0,1},{0,2},{1,3},{2,3},{3,4},{4,3},{2,2},
                            {0,5},{0,5},{5,6}});
    uint64_t exhaustive=0;
    std::vector<std::pair<Node,Node>> possible;
    for (Node u=0;u<4;++u)
        for (Node v=0;v<4;++v)
            if (u!=v) possible.emplace_back(u,v);
    for (unsigned mask=0;mask<(1u<<possible.size());++mask) {
        std::vector<std::pair<Node,Node>> edges;
        for (size_t i=0;i<possible.size();++i)
            if (mask&(1u<<i)) edges.push_back(possible[i]);
        exhaustive+=check_graph(4,edges);
    }

    uint64_t random=0;
    std::mt19937 generator(9321);
    for (unsigned sample=0;sample<160;++sample) {
        const Node n=7+sample%25;
        std::vector<std::pair<Node,Node>> edges;
        for (Node from=0;from<n;++from) {
            for (Node to=0;to<n;++to) {
                if (generator()%100<sample%24) edges.emplace_back(from,to);
            }
            if (from+1<n && sample%4==0) edges.emplace_back(from,from+1);
            if (from && sample%4==1) edges.emplace_back((from-1)/2,from);
            if (from && sample%4==2) edges.emplace_back(0,from);
        }
        random+=check_graph(n,edges);
    }
    std::cout<<"fixtures="<<checked<<" exhaustive="<<exhaustive<<" random="<<random
             <<" total="<<checked+exhaustive+random<<'\n';
}
