#pragma once

#include "compact.hpp"

namespace failure_reach {
struct RankRow {
    std::vector<uint64_t> masks;
    std::vector<uint32_t> prefix;
    std::vector<Milestones> values;
    CompactTable packed;

    explicit RankRow(CompactTable&& row): packed(0,0) {
        std::vector<Node> reached;
        for (Node v = 0; v < row.rows.size(); ++v)
            if (row.rows[v].first != unreachable) reached.push_back(v);
        if (!sparse(row.rows.size(),reached.size())) {
            packed = std::move(row);
            return;
        }
        encode(row.rows.size(),reached,[&](Node v) -> const Milestones& { return row.rows[v]; });
    }

    template<class Fetch>
    RankRow(Node n,const std::vector<Node>& reached,Fetch fetch): packed(0,0) {
        encode(n,reached,fetch);
    }

    static bool sparse(size_t n,size_t reached) {
        const size_t directory = ((n+63)/64)*(sizeof(uint64_t)+sizeof(uint32_t));
        return directory + reached*sizeof(Milestones) < n*sizeof(Milestones)*3/4;
    }

    template<class Fetch>
    void encode(Node n,const std::vector<Node>& reached,Fetch fetch) {
        if (!sparse(n,reached.size())) {
            packed = CompactTable(n,0);
            for (Node v : reached) packed.rows[v] = fetch(v);
            return;
        }
        masks.resize((size_t(n)+63)/64);
        prefix.resize(masks.size());
        values.reserve(reached.size());
        for (Node v : reached) {
            masks[v/64] |= uint64_t(1)<<(v%64);
            values.push_back(fetch(v));
        }
        uint32_t offset = 0;
        for (size_t i=0; i<masks.size(); ++i) {
            prefix[i] = offset;
            offset += __builtin_popcountll(masks[i]);
        }
    }

    bool allows(const Query& q) const {
        if (!packed.rows.empty()) return packed.allows(q.t,q.failed,q.k);
        const uint64_t bit = uint64_t(1)<<(q.t%64);
        const uint64_t mask = masks[q.t/64];
        if (!(mask&bit)) return false;
        return values[prefix[q.t/64]+__builtin_popcountll(mask&(bit-1))].allows(q.failed,q.k);
    }

    size_t bytes() const {
        return masks.capacity()*sizeof(uint64_t)+prefix.capacity()*sizeof(uint32_t)+
            (values.capacity()+packed.rows.capacity())*sizeof(Milestones);
    }
};

class RankBuilder {
    const Graph& g;
    std::vector<uint32_t> row, scratch;
    std::vector<Node> reached, active, touched;
    std::vector<Milestones> state;
    std::vector<Certificate> pending;

    uint32_t discover(Node v,int first) {
        reached.push_back(v);
        state.emplace_back();
        state.back().first = first;
        return row[v] = uint32_t(state.size());
    }
    Certificate at(Node v,int k) const {
        return row[v] ? state[row[v]-1].at(k) : Certificate{};
    }

public:
    explicit RankBuilder(const Graph& graph):g(graph),row(g.n),scratch(g.n) {}

    RankRow build(Node root,int cap) {
        discover(root,0);
        active.push_back(root);
        const auto& adj = g.side[1];
        for (int k=1; k<=cap && !active.empty(); ++k) {
            for (Node u : active) {
                const auto predecessor = at(u,k-1);
                for (Edge e=adj.offsets[u]; e<adj.offsets[u+1]; ++e) {
                    Node v = adj.neighbors[e];
                    if (!scratch[v]) {
                        pending.push_back(at(v,k-1));
                        scratch[v] = uint32_t(pending.size());
                        touched.push_back(v);
                    }
                    merge(pending[scratch[v]-1],predecessor,e);
                }
            }
            active.clear();
            for (Node v : touched) {
                const auto& next = pending[scratch[v]-1];
                scratch[v] = 0;
                if (!row[v]) {
                    auto& entry = state[discover(v,k)-1];
                    entry.size = next.size;
                    for (int j=0; j<next.size; ++j) {
                        entry.edges[j] = next.edges[j];
                        entry.last[j] = cap;
                    }
                    active.push_back(v);
                    continue;
                }
                bool changed = false;
                auto& entry = state[row[v]-1];
                for (int j=0; j<entry.size; ++j) {
                    if (entry.last[j] == cap && !next.has(entry.edges[j])) {
                        entry.last[j] = k-1;
                        changed = true;
                    }
                }
                if (changed) active.push_back(v);
            }
            pending.clear();
            touched.clear();
        }
        active.clear();
        if (RankRow::sparse(g.n,reached.size())) std::sort(reached.begin(),reached.end());
        RankRow result(g.n,reached,[&](Node v) -> const Milestones& { return state[row[v]-1]; });
        for (Node v : reached) row[v] = 0;
        reached.clear();
        state.clear();
        return result;
    }
};
}
