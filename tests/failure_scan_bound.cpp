#include "../src/failure_reachability/exit_events.hpp"
#include "../src/failure_reachability/joint.hpp"
#include <iostream>

using namespace failure_reach;

int main() {
    for (int h = 0; h <= max_hops; ++h) {
        for (int d = 0; d <= h; ++d) {
            const Node t = d, sink = t + 1;
            Node next = sink + 1;
            std::vector<std::pair<Node,Node>> arcs;
            // Bypassing chain edge i adds exactly i hops.
            for (Node i = 1; i <= t; ++i) {
                arcs.emplace_back(i-1, i);
                Node u = i-1;
                for (Node j = 0; j < i; ++j) {
                    arcs.emplace_back(u, next);
                    u = next++;
                }
                arcs.emplace_back(u, i);
            }
            auto scans = [&](const Graph& graph) {
                RankBuildStats a;
                ConstructStats b, c;
                std::array rows{
                    RankBuilder(graph).build<true, false, false, true>(0, h, &a),
                    ExitBuilder(graph).build(0, h, &b, false),
                    JointBuilder(graph).build(0, h, true, true, &c)
                };
                for (const auto& row : rows) {
                    const auto* entry = row.lookup(t);
                    if (!entry || entry->first != d || entry->size != d)
                        throw std::logic_error("incorrect first arrival");
                    for (int i = 1; i <= d; ++i) {
                        if (entry->edges[i-1] != graph.side[1].offsets[i-1] ||
                            entry->last[i-1] != std::min(h, d+i-1))
                            throw std::logic_error("incorrect exit layer");
                    }
                }
                return std::array<Count,3>{a.scans, b.scans, c.scans};
            };
            const auto before = scans(Graph(next, arcs));
            arcs.emplace_back(t, sink);
            const auto after = scans(Graph(next, arcs));
            for (size_t i = 0; i < before.size(); ++i)
                if (after[i] != before[i] + std::min(h-d, d+1))
                    throw std::logic_error("scan bound not attained");
        }
    }
    std::cout << "Verified all (H,d) pairs through H=" << max_hops << " for direct, inplace and joint\n";
}
