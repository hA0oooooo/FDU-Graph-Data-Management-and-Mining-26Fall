#pragma once

#include "rank.hpp"
#include "construct_stats.hpp"

namespace failure_reach {

// A changes when an interval closes. B uses one-hop replacement certificates
// on tight arcs. All four arms share discovery, addressing and queue order.
class JointBuilder {
    static_assert(max_hops<=8);
    const Graph& graph;
    const Node empty;
    std::vector<Node> slot, reached, active, next;
    std::vector<Milestones> state;
    std::vector<uint8_t> pending;

    Node index(Node v) const { return (slot[v]&~empty)-1; }

    template<bool InPlace>
    void discover(Node v,int k,const Certificate& pred,Edge edge,int cap) {
        auto& m=state.emplace_back();
        if constexpr (!InPlace) pending.push_back(0);
        m.first=k;
        if (k) {
            m.edges=pred.edges;
            m.edges[pred.size]=edge;
            m.size=pred.size+1;
            std::fill_n(m.last.begin(),m.size,cap);
        }
        reached.push_back(v);
        slot[v]=Node(state.size()) | (k ? 0 : empty);
        if (k<cap) next.push_back(v);
    }

    // First arrival has no old state to protect. A missing edge here never
    // receives an interval, even if it was present in the first contribution.
    static void intersect_first(Milestones& m,const Certificate& pred,Edge edge) {
        int count=0;
        for (int j=0;j<m.size;++j) {
            const auto id=m.edges[j];
            if (id==edge || pred.has(id)) m.edges[count++]=id;
        }
        m.size=count;
    }

    template<bool InPlace,bool Push,bool Measure>
    RankRow run(Node source,int cap,ConstructStats* stats) {
        const auto& adj=graph.side[1];
        discover<InPlace>(source,0,Certificate{},0,cap);
        for (int k=1;!next.empty();++k) {
            active.swap(next);
            next.clear();
            for (Node u:active) {
                // Copy the previous layer before discovery can reallocate state.
                const auto& from=state[index(u)];
                const bool detour=Push && from.first==k-2;
                Certificate keep, lost;
                keep.size=lost.size=0;
                for (int j=0;j<from.size;++j) {
                    if (from.last[j]>=k-1) keep.add(from.edges[j]);
                    else if (detour) lost.add(from.edges[j]);
                }
                if constexpr (Measure) stats->scans+=adj.degree(u);
                for (Edge e=adj.offsets[u];e<adj.offsets[u+1];++e) {
                    const Node v=adj.neighbors[e];
                    if (slot[v]&empty) continue;
                    if (!slot[v]) {
                        discover<InPlace>(v,k,keep,e,cap);
                        continue;
                    }
                    const Node pos=index(v);
                    auto& m=state[pos];
                    if (m.first==k) {
                        intersect_first(m,keep,e);
                        if (!m.size) slot[v]|=empty;
                        continue;
                    }

                    // For tight u->v, any initially essential ID of v other
                    // than e was essential for u. The lost IDs at u have an
                    // exact +1 detour, hence so do the corresponding IDs of v.
                    const bool push=detour && m.first==k-1;
                    if constexpr (Measure) stats->extra+=push;
                    uint8_t mask=0;
                    if constexpr (!InPlace) mask=pending[pos];
                    bool queued=mask!=0, live=false;
                    int removed=0;
                    for (int j=0;j<m.size;++j) {
                        if (m.last[j]!=cap) {
                            if constexpr (InPlace) queued|=m.last[j]==k-1;
                            continue;
                        }
                        if constexpr (!InPlace) if (mask&(1u<<j)) continue;
                        const Edge id=m.edges[j];
                        if (id!=e && (push ? (!keep.size || lost.has(id)) : !keep.has(id))) {
                            if constexpr (InPlace) m.last[j]=k-1;
                            else mask|=1u<<j;
                            ++removed;
                        } else live=true;
                    }
                    if (!live) slot[v]|=empty;
                    if (!removed) continue;
                    if constexpr (!InPlace) pending[pos]=mask;
                    if (!queued && (!InPlace || k<cap)) next.push_back(v);
                    if constexpr (Measure) {
                        if (push) stats->primary+=removed;
                        else stats->secondary+=removed;
                    }
                }
            }
            // The deferred arm queues terminal updates solely for this commit.
            if constexpr (!InPlace) {
                for (Node v:next) {
                    const Node pos=index(v);
                    const auto mask=pending[pos];
                    if (!mask) continue;
                    auto& m=state[pos];
                    for (int j=0;j<m.size;++j)
                        if (mask&(1u<<j)) m.last[j]=k-1;
                    pending[pos]=0;
                }
                if (k==cap) next.clear();
            }
        }
        if (RankRow::sparse(graph.n,reached.size())) std::sort(reached.begin(),reached.end());
        RankRow result(graph,source,cap,reached,[&](Node v){return state[index(v)];});
        for (Node v:reached) slot[v]=0;
        reached.clear();
        state.clear();
        pending.clear();
        active.clear();
        return result;
    }

    template<bool Measure>
    RankRow choose(Node s,int h,bool inplace,bool push,ConstructStats* p) {
        if (inplace)
            return push ? run<true,true,Measure>(s,h,p) : run<true,false,Measure>(s,h,p);
        return push ? run<false,true,Measure>(s,h,p) : run<false,false,Measure>(s,h,p);
    }

public:
    explicit JointBuilder(const Graph& g):graph(g),empty(g.n<(1u<<31) ? 1u<<31 : 0),slot(g.n) {}

    RankRow build(Node s,int cap,bool inplace,bool push,ConstructStats* p=nullptr) {
        if (s>=graph.n || cap<0 || cap>max_hops)
            throw std::out_of_range("invalid joint builder root or cap");
        return p ? choose<true>(s,cap,inplace,push,p) : choose<false>(s,cap,inplace,push,p);
    }
};

}
