#pragma once

#include "algorithm.hpp"

namespace failure_reach {
constexpr uint64_t no_key = std::numeric_limits<uint64_t>::max();

inline uint64_t fault_key(const Query& q) {
    return uint64_t(q.s)<<32 | q.failed;
}

struct FaultBall {
    uint64_t key = no_key;
    size_t last = 0;
    std::vector<uint8_t> depth;
    std::vector<Node> queue;

    void fill(const Graph& g,const Query& q) {
        key = fault_key(q);
        if (depth.empty()) depth.resize(g.n,unreachable);
        for (Node v : queue) depth[v] = unreachable;
        queue.assign(1,q.s);
        depth[q.s] = 0;
        const auto& out = g.side[1];
        for (size_t i=0; i<queue.size(); ++i) {
            Node u = queue[i];
            if (depth[u]==max_hops) break;
            for (Edge e=out.offsets[u]; e<out.offsets[u+1]; ++e) {
                Node v = out.neighbors[e];
                if (e==q.failed || depth[v]!=unreachable) continue;
                depth[v] = depth[u]+1;
                queue.push_back(v);
            }
        }
    }

    size_t bytes() const { return depth.capacity()+queue.capacity()*sizeof(Node); }
};

struct OnlineLru {
    std::array<FaultBall,12> entries;
    size_t counter = 0, hits = 0;
    bool allows(const Graph& g,const Query& q) {
        FaultBall* least = &entries.front();
        for (auto& item : entries) {
            if (item.key==fault_key(q)) {
                item.last=++counter;
                ++hits;
                return item.depth[q.t]<=q.k;
            }
            if (item.last<least->last) least=&item;
        }
        least->fill(g,q);
        least->last=++counter;
        return least->depth[q.t]<=q.k;
    }
    size_t bytes() const {
        size_t result = sizeof(*this);
        for (const auto& item : entries) result += item.bytes();
        return result;
    }
};

}
