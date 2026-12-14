#pragma once

#include "support_repair.hpp"
#include "../../failure_reachability/replacement_layout.hpp"
#include <optional>

namespace failure_reach {

// One rank array is shared across sources. All other working arrays use BFS
// ranks local to this ball. Tight parallel arcs count as separate supports.
class FusedRepair {
    using Depth = fault_baseline::Depth;
    using Stats = fault_baseline::SupportRepairStats;
    static constexpr Node absent = fault_baseline::absent;
    static constexpr Depth infinity = fault_baseline::infinity;
    struct Step { Node parent; Edge edge; Depth distance; };
    const Graph& graph;
    fault_baseline::ReplacementTable table;
    std::vector<Node> nodes, tight, affected, touched, epoch, slot;
    std::vector<Step> steps;
    std::vector<Edge> offsets, support, lost;
    std::vector<Depth> repaired;
    std::array<std::vector<Node>,max_hops+1> buckets;

    template<bool Fused,bool Measure>
    void collect(Node source,Depth cap,Stats* stats) {
        const auto& out=graph.side[1];
        auto& rank=table.rank;
        nodes.assign(1,source);
        steps.assign(1,{0,absent,0});
        rank[source]=0;
        tight.clear();
        offsets.assign(1,0);
        support.assign(1,0);
        Node start=0;
        for (Depth d=0;d<cap && start<nodes.size();++d) {
            const Node end=nodes.size();
            for (Node i=start;i<end;++i) {
                const Node u=nodes[i];
                if constexpr (Measure) stats->ball_edges+=out.degree(u);
                for (Edge e=out.offsets[u];e<out.offsets[u+1];++e) {
                    const Node v=out.neighbors[e];
                    Node& r=rank[v];
                    // Ranks below end were reached before the new layer.
                    if (r<end) continue;
                    if (r==absent) {
                        r=nodes.size();
                        nodes.push_back(v);
                        steps.push_back({i,e,Depth(d+1)});
                        support.push_back(0);
                    }
                    if constexpr (Fused) {
                        ++support[r];
                        tight.push_back(r);
                    }
                }
                if constexpr (Fused) offsets.push_back(tight.size());
            }
            start=end;
        }
        if constexpr (!Fused) {
            for (Node i=0;i<start;++i) {
                Node u=nodes[i];
                for (Edge j=out.offsets[u];j<out.offsets[u+1];++j) {
                    Node r=rank[out.neighbors[j]];
                    if (steps[r].distance!=steps[i].distance+1) continue;
                    ++support[r];
                    tight.push_back(r);
                }
                offsets.push_back(tight.size());
            }
        }
        offsets.resize(nodes.size()+1,tight.size());
        if constexpr (Measure) stats->tight_edges=tight.size();
    }

    // Affected vertices have lost every shortest path. For a vertex
    // already at cap this proves its replacement distance exceeds cap.
    template<bool SkipLast,bool Direct,bool Measure>
    RankRow solve(Node source,Depth cap,Stats* stats) {
        const auto& out=graph.side[1];
        const auto& in=graph.side[0];
        const auto& rank=table.rank;
        const size_t n=nodes.size();
        std::optional<RankRow> output;
        Milestones* records=nullptr;
        if constexpr (Direct) {
            const bool sparse=RankRow::sparse(graph.n,n);
            slot.resize(n);
            if (sparse) {
                touched=nodes;
                std::sort(touched.begin(),touched.end());
                for (Node i=0;i<n;++i) slot[rank[touched[i]]]=i;
            } else slot=nodes;
            output.emplace(graph,source,cap,sparse ? touched : nodes,[&](Node v) {
                Milestones m;
                m.first=steps[rank[v]].distance;
                return m;
            });
            records=sparse ? output->values.data() : output->packed.rows.data();
        } else {
            table.rows.resize(n);
            for (Node i=0;i<n;++i) {
                const auto& path=steps[i];
                auto& row=table.rows[i];
                row={path.parent,path.edge,path.distance,{}};
                row.failed.fill(path.distance);
            }
        }
        touched.clear();
        epoch.assign(n,0);
        lost.assign(n,0);
        repaired.resize(n);
        for (Node head=1;head<n;++head) {
            if (support[head]!=1) continue;
            const auto failure=steps[head];
            affected.assign(1,head);
            epoch[head]=head;
            for (size_t i=0;i<affected.size();++i) {
                const Node u=affected[i];
                if constexpr (Measure) stats->support_scans+=offsets[u+1]-offsets[u];
                for (Edge j=offsets[u];j<offsets[u+1];++j) {
                    const Node v=tight[j];
                    if (!lost[v]++) touched.push_back(v);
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
            for (Node v:affected) {
                if constexpr (SkipLast) {
                    if (steps[v].distance==cap) {
                        repaired[v]=infinity;
                        continue;
                    }
                }
                const Node t=nodes[v];
                if constexpr (Measure) stats->boundary_scans+=in.degree(t);
                Depth best=infinity;
                for (Edge j=in.offsets[t];j<in.offsets[t+1];++j) {
                    Node r=rank[in.neighbors[j]];
                    // support[head]==1 excludes a parallel arc from this parent.
                    if (r==absent || epoch[r]==head || (v==head && r==failure.parent)) continue;
                    best=std::min(best,Depth(steps[r].distance+1));
                }
                repaired[v]=best<=cap ? best : infinity;
                if (best<cap) buckets[best].push_back(v);
            }
            for (Depth d=failure.distance+1;d<cap;++d) {
                for (Node r:buckets[d]) {
                    if (repaired[r]!=d) continue;
                    const Node u=nodes[r];
                    if constexpr (Measure) stats->repair_scans+=out.degree(u);
                    for (Edge j=out.offsets[u];j<out.offsets[u+1];++j) {
                        const Node v=rank[out.neighbors[j]];
                        if (v==absent || epoch[v]!=head || repaired[v]<=d+1) continue;
                        repaired[v]=d+1;
                        if (d+1<cap) buckets[d+1].push_back(v);
                    }
                }
                buckets[d].clear();
            }
            for (Node v:affected) {
                if constexpr (Direct) {
                    auto& m=records[slot[v]];
                    int i=m.size++;
                    while (i && m.edges[i-1]>failure.edge) {
                        m.edges[i]=m.edges[i-1];
                        m.last[i]=m.last[i-1];
                        --i;
                    }
                    m.edges[i]=failure.edge;
                    m.last[i]=std::min(int(cap),repaired[v]-1);
                } else table.rows[v].failed[failure.distance-1]=repaired[v];
            }
        }
        if constexpr (Direct) return std::move(*output);
        return encode_replacements(graph,source,table,nodes,cap);
    }

    template<bool Measure>
    RankRow run(Node s,int limit,int level,Stats* stats) {
        if (s>=graph.n || level<0 || level>3) throw std::out_of_range("invalid repair parameters");
        const auto cap=fault_baseline::checked_hops(limit);
        if constexpr (Measure) *stats={};
        if (level==0) collect<false,Measure>(s,cap,stats);
        else collect<true,Measure>(s,cap,stats);
        RankRow row=level==3 ? solve<true,true,Measure>(s,cap,stats) :
                    level==2 ? solve<true,false,Measure>(s,cap,stats) :
                               solve<false,false,Measure>(s,cap,stats);
        for (Node v:nodes) table.rank[v]=absent;
        return row;
    }

public:
    explicit FusedRepair(const Graph& g):graph(g) { table.rank.assign(g.n,absent); }
    RankRow build(Node s,int limit,int level=3,Stats* stats=nullptr) {
        return stats ? run<true>(s,limit,level,stats) : run<false>(s,limit,level,nullptr);
    }
};
}
