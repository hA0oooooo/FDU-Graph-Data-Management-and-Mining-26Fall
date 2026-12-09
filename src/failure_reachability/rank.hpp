#pragma once

#include "compact.hpp"
#include <chrono>

namespace failure_reach {
struct RankRow {
    std::vector<uint64_t> masks;
    std::vector<uint32_t> prefix;
    std::vector<Milestones> values;
    CompactTable packed;

    Node nodes, source;
    Edge edge_count;
    int cap;

    template<class Fetch>
    RankRow(const Graph& g,Node root,int limit,const std::vector<Node>& reached,Fetch fetch)
        :packed(0,0),nodes(g.n),source(root),edge_count(g.side[1].neighbors.size()),cap(limit) {
        encode(nodes,reached,fetch);
    }

    static bool sparse(size_t n,size_t reached) {
        const size_t directory = ((n+63)/64)*(sizeof(uint64_t)+sizeof(uint32_t));
        return directory + reached*sizeof(Milestones) < n*sizeof(Milestones)*3/4;
    }

    template<class Fetch>
    void encode(Node n,const std::vector<Node>& reached,Fetch fetch) {
        auto canonical = [&](Node v) {
            Milestones entry = fetch(v);
            for (int i=1; i<entry.size; ++i) {
                for (int j=i; j>0 && entry.edges[j]<entry.edges[j-1]; --j) {
                    std::swap(entry.edges[j],entry.edges[j-1]);
                    std::swap(entry.last[j],entry.last[j-1]);
                }
            }
            return entry;
        };
        if (!sparse(n,reached.size())) {
            packed = CompactTable(n,0);
            for (Node v : reached) packed.rows[v] = canonical(v);
            return;
        }
        masks.resize((size_t(n)+63)/64);
        prefix.resize(masks.size());
        values.reserve(reached.size());
        for (Node v : reached) {
            masks[v/64] |= uint64_t(1)<<(v%64);
            values.push_back(canonical(v));
        }
        uint32_t offset = 0;
        for (size_t i=0; i<masks.size(); ++i) {
            prefix[i] = offset;
            offset += __builtin_popcountll(masks[i]);
        }
    }

    const Milestones* lookup(Node target) const {
        if (!packed.rows.empty()) {
            const auto& entry = packed.rows[target];
            return entry.first == unreachable ? nullptr : &entry;
        }
        const uint64_t bit = uint64_t(1)<<(target%64);
        const uint64_t mask = masks[target/64];
        if (!(mask&bit)) return nullptr;
        return &values[prefix[target/64]+__builtin_popcountll(mask&(bit-1))];
    }

    bool allows(const Query& q) const {
        if (q.s != source || q.t >= nodes || q.failed >= edge_count || q.k < 0 || q.k > cap)
            throw std::out_of_range("query outside Direct-Rank row");
        const auto* entry = lookup(q.t);
        return entry && entry->allows(q.failed,q.k);
    }

    size_t bytes() const {
        return masks.capacity()*sizeof(uint64_t)+prefix.capacity()*sizeof(uint32_t)+
            (values.capacity()+packed.rows.capacity())*sizeof(Milestones);
    }
};

struct RankBuildStats {
    using Clock = std::chrono::steady_clock;
    Clock::duration prepare{}, propagate{}, sort{}, encode{}, reset{};
    Count reached=0, active=0, changed=0, scans=0, merges=0, empty=0;
    std::array<Count,max_hops+1> witness_lengths{};
};

class RankBuilder {
    const Graph& g;
    std::vector<uint32_t> row, scratch;
    std::vector<Node> reached, active, touched;
    std::vector<Milestones> state;
    std::vector<Certificate> pending;
    std::vector<uint8_t> live;

public:
    explicit RankBuilder(const Graph& graph):g(graph),scratch(g.n) {}

    template<bool Delta=true,bool Dense=false,bool SkipEmpty=false,bool Measure=false>
    RankRow build(Node root,int cap,RankBuildStats* stats=nullptr) {
        if (root >= g.n || cap < 0 || cap > max_hops)
            throw std::out_of_range("invalid Direct-Rank root or cap");

        using Clock = RankBuildStats::Clock;
        Clock::time_point mark;
        if constexpr (Measure) mark = Clock::now();
        auto phase = [&](auto member) {
            if constexpr (Measure) {
                const auto now = Clock::now();
                stats->*member += now-mark;
                mark = now;
            }
        };
        if constexpr (Dense) state.resize(g.n);
        else row.resize(g.n);
        if constexpr (SkipEmpty && Dense) live.resize(g.n);

        auto slot = [&](Node v) -> uint32_t {
            if constexpr (Dense) return v;
            return row[v]-1;
        };
        auto known = [&](Node v) {
            if constexpr (Dense) return state[v].first != unreachable;
            return row[v] != 0;
        };
        auto at = [&](Node v,int k) {
            return known(v) ? state[slot(v)].at(k) : Certificate{};
        };
        auto discover = [&](Node v,int k,const Certificate& witness) {
            reached.push_back(v);
            if constexpr (!Dense) {
                state.emplace_back();
                row[v] = state.size();
                if constexpr (SkipEmpty) live.push_back(0);
            }
            auto& entry = state[slot(v)];
            entry.first = k;
            entry.size = witness.size;
            for (int j=0; j<witness.size; ++j) {
                entry.edges[j] = witness.edges[j];
                entry.last[j] = cap;
            }
            if constexpr (SkipEmpty) live[slot(v)] = witness.size;
        };

        Certificate origin;
        origin.size = 0;
        discover(root,0,origin);
        active.push_back(root);
        phase(&RankBuildStats::prepare);
        const auto& adj = g.side[1];
        for (int k=1; k<=cap && !active.empty(); ++k) {
            for (Node u : active) {
                if constexpr (Measure) ++stats->active;
                const auto predecessor = at(u,k-1);
                for (Edge e=adj.offsets[u]; e<adj.offsets[u+1]; ++e) {
                    if constexpr (Measure) ++stats->scans;
                    Node v = adj.neighbors[e];
                    if constexpr (SkipEmpty) {
                        if (known(v) && live[slot(v)] == 0) continue;
                    }
                    if (!scratch[v]) {
                        pending.push_back(at(v,k-1));
                        scratch[v] = uint32_t(pending.size());
                        touched.push_back(v);
                    }
                    if constexpr (Measure) ++stats->merges;
                    merge(pending[scratch[v]-1],predecessor,e);
                }
            }
            if constexpr (Delta) active.clear();
            for (Node v : touched) {
                const auto& next = pending[scratch[v]-1];
                scratch[v] = 0;
                if (!known(v)) {
                    discover(v,k,next);
                    active.push_back(v);
                    continue;
                }
                auto& entry = state[slot(v)];
                int removed = 0;
                for (int j=0; j<entry.size; ++j) {
                    if (entry.last[j] == cap && !next.has(entry.edges[j])) {
                        entry.last[j] = k-1;
                        ++removed;
                    }
                }
                if constexpr (SkipEmpty) live[slot(v)] -= removed;
                if constexpr (Delta) if (removed) active.push_back(v);
                if constexpr (Measure) stats->changed += removed != 0;
            }
            pending.clear();
            touched.clear();
        }
        phase(&RankBuildStats::propagate);
        if (RankRow::sparse(g.n,reached.size())) std::sort(reached.begin(),reached.end());
        phase(&RankBuildStats::sort);
        RankRow result(g,root,cap,reached,[&](Node v) -> const Milestones& { return state[slot(v)]; });
        phase(&RankBuildStats::encode);
        if constexpr (Measure) {
            stats->reached += reached.size();
            for (Node v : reached) {
                const auto& entry = state[slot(v)];
                ++stats->witness_lengths[entry.size];
                stats->empty += entry.at(cap).size == 0;
            }
        }
        active.clear();
        for (Node v : reached) {
            if constexpr (Dense) state[v].first = unreachable;
            else row[v] = 0;
        }
        reached.clear();
        if constexpr (!Dense) {
            state.clear();
            if constexpr (SkipEmpty) live.clear();
        }
        phase(&RankBuildStats::reset);
        return result;
    }
};
}
