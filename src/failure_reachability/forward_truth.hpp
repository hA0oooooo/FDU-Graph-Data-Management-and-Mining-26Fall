#pragma once
#include "algorithm.hpp"

namespace failure_reach {
// One bit per independent forward BFS. Each batch shares a source, not a fault.
// An arc transmits all newly reached bits except those failing its CSR ID.
inline std::vector<uint8_t> forward_truth(const Graph& g, const std::vector<Query>& batch) {
    using Mask = unsigned __int128;
    if (batch.empty() || batch.size() > 128) throw std::invalid_argument("invalid truth batch");
    const auto& out = g.side[1];
    const Node s = batch.front().s;
    struct State { Mask seen = 0, delta = 0, pending = 0; };
    std::vector<State> state(g.n);
    std::vector<uint8_t> has_fault(g.n), answers(batch.size());
    std::vector<Node> active{s}, next;
    std::array<Mask, max_hops+1> expires{};
    for (size_t i = 0; i < batch.size(); ++i) {
        const auto& q = batch[i];
        if (q.s != s || q.s >= g.n || q.t >= g.n || q.u >= g.n || q.k < 0 || q.k > max_hops ||
            q.failed < out.offsets[q.u] ||
            q.failed >= out.offsets[q.u+1] || out.neighbors[q.failed] != q.v)
            throw std::invalid_argument("inconsistent fault batch");
        has_fault[q.u] = 1;
        expires[q.k] |= Mask{1} << i;
        state[s].seen |= Mask{1} << i;
    }
    Mask live = state[s].delta = state[s].seen;
    for (int depth = 0; depth <= max_hops; ++depth) {
        for (size_t i = 0; i < batch.size(); ++i)
            if (batch[i].k == depth) answers[i] = (state[batch[i].t].seen >> i) & 1;
        live &= ~expires[depth];
        if (!live) break;
        next.clear();
        for (Node u : active) {
            const Mask bits = state[u].delta & live;
            if (!bits) continue;
            for (Edge e = out.offsets[u]; e < out.offsets[u+1]; ++e) {
                const Node v = out.neighbors[e];
                auto& target = state[v];
                Mask added = bits & ~target.seen;
                if (!added) continue;
                if (has_fault[u])
                    for (size_t i = 0; i < batch.size(); ++i)
                        if (batch[i].failed == e) added &= ~(Mask{1} << i);
                if (!added) continue;
                if (!target.pending) next.push_back(v);
                target.pending |= added;
            }
        }
        for (Node v : next) {
            auto& item = state[v];
            item.seen |= item.pending;
            item.delta = item.pending;
            item.pending = 0;
        }
        active.swap(next);
    }
    return answers;
}
}
