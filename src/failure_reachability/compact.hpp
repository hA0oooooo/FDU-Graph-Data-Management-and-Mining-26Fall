#pragma once

#include "algorithm.hpp"

namespace failure_reach {

struct Milestones {
    std::array<Edge,max_hops> edges{};
    std::array<uint8_t,max_hops> last{};
    uint8_t first = unreachable;
    uint8_t size = 0;

    bool allows(Edge failure,int k) const {
        if (first > k) return false;
        for (int i = 0; i < size; ++i)
            if (edges[i] == failure && k <= last[i]) return false;
        return true;
    }

    Certificate at(int k) const {
        Certificate result;
        if (first > k) return result;
        result.size = 0;
        for (int i = 0; i < size; ++i)
            if (k <= last[i]) result.add(edges[i]);
        return result;
    }
};

struct CompactTable {
    std::vector<Milestones> rows;
    Count scans = 0, changed = 0;
    CompactTable(Node nodes,int): rows(nodes) {}

    void reach(Node v,int first,int) { rows[v].first = first; }
    void invalidate(Node v,Edge failure,int,int last) {
        auto& r = rows[v];
        assert(r.size < max_hops);
        r.edges[r.size] = failure;
        r.last[r.size] = last;
        ++r.size;
    }
    bool allows(Node v,Edge failure,int k) const { return rows[v].allows(failure,k); }
};

inline CompactTable milestones(const Graph& g,Node s,int cap,bool delta) {
    CompactTable table(g.n,cap);
    table.reach(s,0,cap);
    std::vector<Node> active{s}, touched;
    std::vector<int> slot(g.n,-1);
    std::vector<Certificate> pending;
    const auto& adj = g.side[1];
    for (int k = 1; k <= cap && !active.empty(); ++k) {
        for (Node u : active) {
            auto predecessor = table.rows[u].at(k-1);
            for (Edge e = adj.offsets[u]; e < adj.offsets[u+1]; ++e) {
                ++table.scans;
                Node v = adj.neighbors[e];
                if (slot[v] < 0) {
                    slot[v] = int(pending.size());
                    pending.push_back(table.rows[v].at(k-1));
                    touched.push_back(v);
                }
                merge(pending[slot[v]],predecessor,e);
            }
        }
        if (delta) active.clear();
        for (Node v : touched) {
            const Certificate& next = pending[slot[v]];
            slot[v] = -1;
            auto& state = table.rows[v];
            if (state.first == unreachable) {
                table.reach(v,k,cap);
                for (int j = 0; j < next.size; ++j) table.invalidate(v,next.edges[j],k,cap);
                active.push_back(v);
            } else {
                bool changed = false;
                for (int j = 0; j < state.size; ++j) {
                    if (state.last[j] == cap && !next.has(state.edges[j])) {
                        changed = true;
                        state.last[j] = k-1;
                    }
                }
                if (!changed) continue;
                if (delta) active.push_back(v);
            }
            ++table.changed;
        }
        pending.clear();
        touched.clear();
    }
    return table;
}

inline bool equivalent(Certificate x,Certificate y) {
    if (x.size != y.size) return false;
    if (x.size == unreachable) return true;
    for (int i = 0; i < x.size; ++i) if (!y.has(x.edges[i])) return false;
    return true;
}

inline bool equal(const CompactTable& a,const CompactTable& b) {
    if (a.rows.size() != b.rows.size()) return false;
    for (Node v = 0; v < a.rows.size(); ++v) {
        const auto& x = a.rows[v]; const auto& y = b.rows[v];
        if (x.first != y.first || x.size != y.size) return false;
        for (int j = 0; j < x.size; ++j) {
            bool found = false;
            for (int i = 0; i < y.size; ++i)
                found |= x.edges[j] == y.edges[i] && x.last[j] == y.last[i];
            if (!found) return false;
        }
    }
    return true;
}
}
