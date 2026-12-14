#include "../src/failure_reachability/construct.hpp"
#include "../src/failure_reachability/joint.hpp"
#include <iostream>

using namespace failure_reach;
using Arc = std::pair<Node, Node>;

struct Totals {
    Count reachable = 0, flips = 0, detour_yes = 0, detour_no = 0;
};

// One source of the frozen email-Eu-core panel. Read the edge list independently
// of the index CSR. The input is sorted by tail, so a line number is an edge ID.
int main(int argc, char** argv) {
    if (argc != 3) return 1;
    constexpr Node n = 1005;
    constexpr int h = 6;
    const Node s = std::stoul(argv[2]);
    std::ifstream file(argv[1]);
    std::vector<Arc> edges;
    std::vector<std::vector<Edge>> out(n);
    Node u, v;
    while (file >> u >> v) {
        if (!edges.empty() && u < edges.back().first) return 2;
        out.at(u).push_back(edges.size());
        edges.emplace_back(u, v);
    }
    if (!file.eof() || edges.size() != 25571 || s >= n) return 2;
    const auto g = Graph::load(n, argv[1]);
    const std::array names{"direct", "inplace", "joint", "fused", "push"};
    const std::array rows{
        RankBuilder(g).build(s, h),
        ExitBuilder(g).build(s, h, nullptr, false),
        JointBuilder(g).build(s, h, true, true),
        FusedRepair(g).build(s, h, 3, nullptr),
        MixBuilder(g).build(s, h, nullptr, 1)
    };

    auto bfs = [&](Edge omit) {
        std::array<int, n> dist;
        dist.fill(h + 1);
        dist[s] = 0;
        std::array<Node, n> queue{s};
        size_t end = 1;
        for (size_t i = 0; i < end; ++i) {
            Node a = queue[i];
            if (dist[a] == h) break;
            for (Edge e : out[a]) {
                Node b = edges[e].second;
                if (e == omit || dist[b] <= h) continue;
                dist[b] = dist[a] + 1;
                queue[end++] = b;
            }
        }
        return dist;
    };
    const auto d = bfs(UINT32_MAX);
    std::array<Totals, h + 1> sums{};
    for (Edge e = 0; e < edges.size(); ++e) {
        const auto r = bfs(e);
        for (Node t = 0; t < n; ++t) {
            if (r[t] < d[t]) return 3;
            for (int k = 0; k <= h; ++k) {
                Query q{s, t, k, edges[e].first, edges[e].second, e};
                const bool answer = r[t] <= k;
                for (size_t i = 0; i < rows.size(); ++i) {
                    if (rows[i].allows(q) != answer) {
                        std::cerr << names[i] << " mismatch s,t,e,k = "
                                  << s << ',' << t << ',' << e << ',' << k << '\n';
                        return 4;
                    }
                }
                auto& x = sums[k];
                x.reachable += d[t] <= k;
                x.flips += d[t] <= k && !answer;
                if (d[t] < k && r[t] > d[t]) {
                    if (answer) ++x.detour_yes;
                    else ++x.detour_no;
                }
            }
        }
    }
    for (int k = 0; k <= h; ++k) {
        const auto& x = sums[k];
        std::cout << s << '\t' << k << '\t' << edges.size() * n << '\t'
                  << x.reachable << '\t' << x.flips << '\t'
                  << x.detour_yes << '\t' << x.detour_no << '\n';
    }
}
