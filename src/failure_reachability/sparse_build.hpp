#pragma once

#include "rank.hpp"
#include <optional>
#include <unordered_map>

namespace failure_reach {
constexpr Node sparse_build_min_nodes = 65536;
constexpr size_t sparse_build_arc_budget = 256;

struct SparseBuildStats {
    bool local = false;
    size_t probe_edges = 0, local_vertices = 0;
};

namespace sparse_build_detail {
// Edges are appended in local CSR tail order. The same position in original_edge
// is therefore the failing edge ID in the original graph.
struct Ball {
    std::vector<Node> original_vertex;
    std::unordered_map<Node,Node> local_id;
    std::vector<std::pair<Node,Node>> edges;
    std::vector<Edge> original_edge;

    Node intern(Node v) {
        auto [it,fresh] = local_id.try_emplace(v,Node(original_vertex.size()));
        if (fresh) original_vertex.push_back(v);
        return it->second;
    }
};

inline std::optional<Ball> bounded_ball(const Graph& g,Node root,int cap,SparseBuildStats* stats) {
    const auto& out = g.side[1];
    if (cap && out.degree(root) > sparse_build_arc_budget) return std::nullopt;
    Ball ball;
    ball.intern(root);
    size_t begin = 0;
    for (int level = 0; level < cap && begin < ball.original_vertex.size(); ++level) {
        const size_t end = ball.original_vertex.size();
        for (; begin < end; ++begin) {
            Node u = ball.original_vertex[begin];
            if (ball.edges.size() + out.degree(u) > sparse_build_arc_budget) {
                if (stats) {
                    stats->probe_edges = ball.edges.size();
                    stats->local_vertices = ball.original_vertex.size();
                }
                return std::nullopt;
            }
            for (Edge e = out.offsets[u]; e < out.offsets[u+1]; ++e) {
                Node v = ball.intern(out.neighbors[e]);
                ball.edges.emplace_back(Node(begin),v);
                ball.original_edge.push_back(e);
            }
        }
    }
    if (stats) {
        stats->probe_edges = ball.edges.size();
        stats->local_vertices = ball.original_vertex.size();
        stats->local = true;
    }
    return ball;
}
}

inline RankRow build_sparse_rank(const Graph& g,Node root,int cap,SparseBuildStats* stats=nullptr) {
    if (root >= g.n || cap < 0 || cap > max_hops)
        throw std::out_of_range("invalid Direct-Rank root or cap");
    if (stats) *stats = {};
    if (g.n >= sparse_build_min_nodes) {
        auto ball = sparse_build_detail::bounded_ball(g,root,cap,stats);
        if (ball) {
            Graph local(Node(ball->original_vertex.size()),ball->edges);
            RankRow compact = RankBuilder(local).build(0,cap);
            // RankRow requires increasing original target IDs for bitmap rows.
            std::sort(ball->original_vertex.begin(),ball->original_vertex.end());
            return RankRow(g,root,cap,ball->original_vertex,[&](Node original) {
                Milestones record = *compact.lookup(ball->local_id.at(original));
                for (int i=0; i<record.size; ++i)
                    record.edges[i] = ball->original_edge[record.edges[i]];
                return record;
            });
        }
    }
    return RankBuilder(g).build(root,cap);
}
}
