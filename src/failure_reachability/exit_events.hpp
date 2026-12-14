#pragma once

#include "rank.hpp"
#include "construct_stats.hpp"

namespace failure_reach {

// Layer k writes last=k-1. Even if u has already been updated in this
// layer, its layer k-1 evidence can still be read without a pending table.
class ExitBuilder {
    const Graph& graph;
    const Node empty_bit;
    std::vector<Node> slot, reached, active, next;
    std::vector<Milestones> state;

    Milestones& row(Node v) { return state[(slot[v]&~empty_bit)-1]; }

    void discover(Node v,int k,const Certificate& pred,Edge edge,int cap) {
        auto& m=state.emplace_back();
        m.first=k;
        if (k) {
            m.edges=pred.edges;
            m.edges[pred.size]=edge;
            m.size=pred.size+1;
            std::fill_n(m.last.begin(),m.size,cap);
        }
        reached.push_back(v);
        slot[v]=Node(state.size()) | (k ? 0 : empty_bit);
        if (k<cap) next.push_back(v);
    }

    // Within the first layer of v, incomplete intersections are provisional.
    // Discard absent IDs entirely instead of emitting zero-length intervals.
    static void intersect_first(Milestones& m,const Certificate& pred,Edge edge) {
        int count=0;
        for (int i=0;i<m.size;++i) {
            Edge old=m.edges[i];
            if (old==edge || pred.has(old)) m.edges[count++]=old;
        }
        for (int i=count;i<m.size;++i) {
            m.edges[i]=0;
            m.last[i]=0;
        }
        m.size=count;
    }

    template<bool Events,bool Measure>
    RankRow run(Node source,int cap,ConstructStats* stats) {
        const auto& adj=graph.side[1];
        discover(source,0,Certificate{},0,cap);
        for (int k=1;!next.empty();++k) {
            active.swap(next);
            next.clear();
            for (Node u:active) {
                // Copy before appending to state, which may reallocate.
                const auto& prev=row(u);
                const bool again=prev.first<k-1;
                const bool erase=Events && again;
                Certificate msg;
                msg.size=0;
                for (int j=0;j<prev.size;++j)
                    if (erase ? prev.last[j]==k-2 : prev.last[j]>=k-1)
                        msg.add(prev.edges[j]);
                if constexpr (Measure) {
                    const Count degree=adj.degree(u);
                    stats->scans+=degree;
                    if (again) {
                        stats->extra+=degree;
                        stats->primary+=degree*msg.size;
                    }
                }
                for (Edge e=adj.offsets[u];e<adj.offsets[u+1];++e) {
                    const Node v=adj.neighbors[e];
                    if (slot[v]&empty_bit) continue;
                    if (!slot[v]) {
                        assert(!again);
                        discover(v,k,msg,e,cap);
                        continue;
                    }
                    auto& m=row(v);
                    if (m.first==k) {
                        assert(!again);
                        intersect_first(m,msg,e);
                        if (!m.size) slot[v]|=empty_bit;
                        continue;
                    }
                    bool queued=false,live=false;
                    int removed=0;
                    for (int j=0;j<m.size;++j) {
                        if (m.last[j]!=cap) {
                            queued|=m.last[j]==k-1;
                            continue;
                        }
                        const Edge id=m.edges[j];
                        if (id!=e && msg.has(id)==erase) {
                            m.last[j]=k-1;
                            ++removed;
                        } else live=true;
                    }
                    if (!live) slot[v]|=empty_bit;
                    if (removed && !queued && k<cap) next.push_back(v);
                    if constexpr (Measure) if (again) stats->secondary+=removed;
                }
            }
        }
        if (RankRow::sparse(graph.n,reached.size())) std::sort(reached.begin(),reached.end());
        RankRow result(graph,source,cap,reached,[&](Node v){ return row(v); });
        for (Node v:reached) slot[v]=0;
        reached.clear();
        state.clear();
        active.clear();
        return result;
    }

public:
    // For graphs using all 32 address bits, disable the empty-set shortcut.
    explicit ExitBuilder(const Graph& g)
        :graph(g),empty_bit(g.n<(1u<<31) ? 1u<<31 : 0),slot(g.n) {}

    RankRow build(Node s,int h,ConstructStats* p=nullptr,bool delta=true) {
        if (s>=graph.n || h<0 || h>max_hops) throw std::out_of_range("invalid exit builder root or cap");
        if (p) return delta ? run<true,true>(s,h,p) : run<false,true>(s,h,p);
        return delta ? run<true,false>(s,h,p) : run<false,false>(s,h,p);
    }
};
}
