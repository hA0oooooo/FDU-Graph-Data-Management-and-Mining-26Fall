#pragma once

#include <algorithm>
#include <cstdint>
#include <vector>

#include "../../benchmark/graph.hpp"

namespace fault_baseline {

// Maintain the capped Bellman distances under deletion, with a rollback log
// so the next scenario always starts at the original graph.
class BoundedESTree {
    using Node = khop::Node;
    struct Level {
        uint32_t parents = 0;
        uint8_t distance;
    };
    struct Change {
        Node node;
        Level before;
    };

    const khop::Graph& graph;
    Node source;
    uint8_t absent;
    std::vector<Level> levels;
    std::vector<uint8_t> dirty;
    std::vector<Change> undo;
    std::vector<Node> pending;
    uint32_t active_edge = UINT32_MAX;

    Level& edit(Node v) {
        if (!dirty[v]) {
            undo.push_back({v, levels[v]});
            dirty[v] = true;
        }
        return levels[v];
    }

public:
    BoundedESTree(const khop::Graph& g, Node root, unsigned cap)
        : graph(g), source(root), absent(cap + 1), levels(g.n, {0, absent}), dirty(g.n) {
        std::vector<Node> queue{root};
        levels[root].distance = 0;
        const auto& out = graph.side[1];
        for (size_t i = 0; i < queue.size(); ++i) {
            Node u = queue[i];
            unsigned next = levels[u].distance + 1;
            if (next == absent) break;
            for (auto e = out.offsets[u]; e < out.offsets[u+1]; ++e) {
                Node v = out.neighbors[e];
                if (levels[v].distance == absent) {
                    levels[v].distance = next;
                    queue.push_back(v);
                }
                if (levels[v].distance == next) ++levels[v].parents;
            }
        }
    }

    void restore() {
        for (const auto& change : undo) {
            levels[change.node] = change.before;
            dirty[change.node] = false;
        }
        undo.clear();
        active_edge = UINT32_MAX;
    }

    void exclude(Node tail, Node head, uint32_t edge) {
        if (active_edge == edge) return;
        restore();
        active_edge = edge;
        if (levels[head].distance == absent ||
            levels[head].distance != levels[tail].distance + 1) return;
        if (--edit(head).parents) return;

        const auto& in = graph.side[0];
        const auto& out = graph.side[1];
        pending.assign(1, head);
        for (size_t i = 0; i < pending.size(); ++i) {
            Node v = pending[i];
            unsigned old = levels[v].distance;
            if (levels[v].parents || old == absent) continue;
            Level updated{0, absent};
            for (auto e = in.offsets[v]; e < in.offsets[v+1]; ++e) {
                Node u = in.neighbors[e];
                if (u == v || (u == tail && v == head)) continue;
                unsigned candidate = levels[u].distance + 1;
                if (candidate < updated.distance) updated = {1, uint8_t(candidate)};
                else if (candidate == updated.distance && candidate < absent) ++updated.parents;
            }
            edit(v) = updated;
            for (auto e = out.offsets[v]; e < out.offsets[v+1]; ++e) {
                Node target = out.neighbors[e];
                if (e == edge || target == v || target == source) continue;
                unsigned distance = levels[target].distance;
                if (distance == absent) continue;
                if (distance == old + 1 && !--edit(target).parents) pending.push_back(target);
                if (distance == updated.distance + 1u) ++edit(target).parents;
            }
        }
    }

    unsigned distance(Node v) const { return levels[v].distance; }

    size_t index_bytes() const { return levels.capacity() * sizeof(Level); }
    size_t work_bytes() const {
        return dirty.capacity() + undo.capacity() * sizeof(Change) + pending.capacity() * sizeof(Node);
    }
};

}
