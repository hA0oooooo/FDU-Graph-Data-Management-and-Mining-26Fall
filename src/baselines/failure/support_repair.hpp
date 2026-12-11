#pragma once

#include "replacement.hpp"
#include <chrono>

namespace fault_baseline {

struct SupportRepairStats {
    uint64_t ball_edges=0, tight_edges=0, processed_faults=0, affected_targets=0;
    uint64_t support_scans=0, boundary_scans=0, repair_scans=0, support_resets=0;
    uint64_t row_init_ns=0, dag_ns=0, affected_repair_ns=0;
};

// Distances outside a failed edge's affected set retain a shortest path in the
// original shortest-path DAG. Only the set that lost all support needs repair.
class SupportRepair {
    const Graph& graph;
    Node source;
    Depth cap;

public:
    SupportRepair(const Graph& g,Node s,int limit=max_hops)
        :graph(g),source(s),cap(checked_hops(limit)) {}

    template<bool Measure=false, bool TimeStages=false>
    ReplacementTable build(std::vector<Node>* reached=nullptr, SupportRepairStats* stats=nullptr) const {
        static_assert(!TimeStages || Measure);
        using Clock = std::chrono::steady_clock;
        Clock::time_point checkpoint;
        if constexpr (Measure) {
            assert(stats);
            *stats={};
        }
        if constexpr (TimeStages) checkpoint=Clock::now();
        auto elapsed = [&](uint64_t SupportRepairStats::* field) {
            if constexpr (TimeStages) {
                const auto now=Clock::now();
                stats->*field=std::chrono::duration_cast<std::chrono::nanoseconds>(now-checkpoint).count();
                checkpoint=now;
            }
        };
        Tree tree(graph,source,cap);
        const auto& out=graph.side[1];
        const auto& in=graph.side[0];
        const auto& nodes=tree.queue;
        const size_t n=nodes.size();
        ReplacementTable index;
        index.rank.assign(graph.n,absent);
        index.rows.reserve(n);
        for (Node v:nodes) {
            index.rank[v]=index.rows.size();
            const Depth original=Depth(tree.distance[v]);
            ReplacementRow row{index.rank[tree.parent[v]],tree.link[v],original,{}};
            row.failed.fill(original);
            index.rows.push_back(row);
        }

        elapsed(&SupportRepairStats::row_init_ns);

        // Compact rank-space CSR for tight outgoing edges. Parallel arcs are
        // distinct supports because a single failure removes just one edge ID.
        std::vector<Edge> offsets(n+1), support(n);
        std::vector<Node> tight;
        for (size_t i=0;i<n;++i) {
            const Node u=nodes[i];
            const int depth=tree.distance[u];
            if (depth<cap) {
                for (Edge e=out.offsets[u];e<out.offsets[u+1];++e) {
                    const Node v=out.neighbors[e];
                    if (tree.distance[v]!=depth+1) continue;
                    const Node rank=index.rank[v];
                    tight.push_back(rank);
                    ++support[rank];
                }
            }
            offsets[i+1]=tight.size();
        }
        elapsed(&SupportRepairStats::dag_ns);
        if constexpr (Measure) {
            stats->ball_edges=tree.scans;
            stats->tight_edges=tight.size();
        }

        std::vector<Node> affected, touched, epoch(n);
        std::vector<Edge> lost(n);
        std::vector<Depth> repair(n);
        std::array<std::vector<Node>,max_hops+1> buckets;
        // A non-tree fault leaves the source tree intact. If the head has a
        // second tight incoming arc, its entire tree suffix also survives.
        for (Node head=1;head<n;++head) {
            if (support[head]!=1) continue;
            const Node failed_parent=tree.parent[nodes[head]];
            const unsigned slot=index.rows[head].original-1;
            affected.assign(1,head);
            epoch[head]=head;
            for (size_t i=0;i<affected.size();++i) {
                const Node u=affected[i];
                if constexpr (Measure) stats->support_scans+=offsets[u+1]-offsets[u];
                for (Edge e=offsets[u];e<offsets[u+1];++e) {
                    const Node v=tight[e];
                    if (lost[v]++==0) touched.push_back(v);
                    if (lost[v]==support[v]) {
                        epoch[v]=head;
                        affected.push_back(v);
                    }
                }
            }
            if constexpr (Measure) {
                ++stats->processed_faults;
                stats->affected_targets+=affected.size();
                stats->support_resets+=touched.size();
            }
            for (Node v:touched) lost[v]=0;
            touched.clear();

            // Seed each affected vertex from the last entrance of a surviving
            // path. Outside the H-ball, no deleted-graph prefix fits the bound.
            for (Node v:affected) {
                const Node target=nodes[v];
                Depth best=infinity;
                if constexpr (Measure) stats->boundary_scans+=in.degree(target);
                for (Edge e=in.offsets[target];e<in.offsets[target+1];++e) {
                    const Node from=in.neighbors[e];
                    if (v==head && from==failed_parent) continue;
                    const Node rank=index.rank[from];
                    if (rank==absent || epoch[rank]==head) continue;
                    best=std::min(best,Depth(index.rows[rank].original+1));
                }
                repair[v]=best<=cap ? best : infinity;
                if (best<cap) buckets[best].push_back(v);
            }

            for (Depth depth=1;depth<cap;++depth) {
                for (Node rank:buckets[depth]) {
                    if (repair[rank]!=depth) continue;
                    const Node u=nodes[rank];
                    if constexpr (Measure) stats->repair_scans+=out.degree(u);
                    for (Edge e=out.offsets[u];e<out.offsets[u+1];++e) {
                        const Node v=index.rank[out.neighbors[e]];
                        if (v==absent || epoch[v]!=head || repair[v]<=depth+1) continue;
                        repair[v]=depth+1;
                        if (repair[v]<cap) buckets[repair[v]].push_back(v);
                    }
                }
                buckets[depth].clear();
            }
            for (Node v:affected) index.rows[v].failed[slot]=repair[v];
        }
        elapsed(&SupportRepairStats::affected_repair_ns);
        if (reached) *reached=std::move(tree.queue);
        return index;
    }
};

}
