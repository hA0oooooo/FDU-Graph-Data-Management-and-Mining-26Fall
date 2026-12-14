#include "../src/failure_reachability/forward_truth.hpp"
#include <iostream>

using namespace failure_reach;

int main() {
    // Exhaust the 3^6 multiplicities of arcs on 3 vertices, with self loops.
    // With two copies 0->1 and a third outgoing arc, bidirectional BFS starts
    // on the incoming side of 1 and must retain one of the two copies.
    size_t checked = 0;
    for (int code = 0; code < 729; ++code) {
        std::vector<std::pair<Node,Node>> edges;
        int digits = code;
        for (Node u = 0; u < 3; ++u) {
            for (Node v = 0; v < 3; ++v) {
                int copies = u == v ? 1 : digits % 3;
                if (u != v) digits /= 3;
                for (int n = 0; n < copies; ++n) edges.emplace_back(u, v);
            }
        }
        const Graph g(3, edges);
        Search search(g);
        for (Node s = 0; s < g.n; ++s) {
            const auto table = repair(g, Tree(g,s,max_hops), max_hops);
            std::vector<Query> batch;
            std::vector<uint8_t> truth;
            auto check = [&]() {
                assert(forward_truth(g, batch) == truth);
                checked += batch.size();
                batch.clear();
                truth.clear();
            };
            for (Edge e = 0; e < edges.size(); ++e) {
                const auto [u,v] = edges[e];
                std::array<bool,3> seen{};
                seen[s] = true;
                for (int k = 0; k <= max_hops; ++k) {
                    for (Node t = 0; t < g.n; ++t) {
                        Query q{s,t,k,u,v,e};
                        assert(search.run(q,false) == seen[t]);
                        assert(search.run(q,true) == seen[t]);
                        assert(table.at(t,k).allows(e) == seen[t]);
                        batch.push_back(q);
                        truth.push_back(seen[t]);
                        if (batch.size() == 86) check();
                    }
                    auto next = seen;
                    for (Edge i = 0; i < edges.size(); ++i)
                        if (i != e && seen[edges[i].first]) next[edges[i].second] = true;
                    seen = next;
                }
            }
            if (!batch.empty()) check();
        }
    }
    std::cout << checked << " single-arc deletions on directed multigraphs\n";
}
