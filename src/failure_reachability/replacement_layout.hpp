#pragma once

#include "rank.hpp"
#include "../baselines/failure/replacement.hpp"

namespace failure_reach {
inline RankRow encode_replacements(const Graph& g, Node source,
                            const fault_baseline::ReplacementTable& table,
                            std::vector<Node>& reached,int cap=max_hops) {
    if (RankRow::sparse(g.n,reached.size())) std::sort(reached.begin(),reached.end());
    return RankRow(g,source,cap,reached,[&](Node target) {
        const auto& distance = table.rows[table.rank[target]];
        Milestones entry;
        entry.first = distance.original;
        for (Node r=table.rank[target]; table.rows[r].original; r=table.rows[r].parent) {
            const auto& step = table.rows[r];
            const int after = distance.failed[step.original-1];
            if (after <= distance.original) continue;
            entry.edges[entry.size] = step.incoming;
            entry.last[entry.size++] = std::min(cap,after-1);
        }
        return entry;
    });
}

inline uint64_t canonical(const std::vector<RankRow>& rows) {
    uint64_t digest = 14695981039346656037ULL;
    auto add = [&](uint32_t value) {
        for (unsigned shift=0; shift<32; shift+=8) {
            digest ^= (value>>shift)&255;
            digest *= 1099511628211ULL;
        }
    };
    for (const auto& row : rows) {
        add(row.source);
        add(row.cap);
        for (Node v=0; v<row.nodes; ++v) {
            const auto* entry = row.lookup(v);
            if (!entry) continue;
            add(v);
            add(entry->first);
            add(entry->size);
            for (int i=0; i<entry->size; ++i) {
                add(entry->edges[i]);
                add(entry->last[i]);
            }
        }
    }
    return digest;
}

}
