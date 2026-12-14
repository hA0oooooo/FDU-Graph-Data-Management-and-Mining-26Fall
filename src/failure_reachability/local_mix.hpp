#pragma once

#include "construct_stats.hpp"
#include "rank.hpp"

namespace failure_reach {

// Each failure owns a subgraph of vertices that lost all shortest paths.
// A one-hop detour meets their lower bound and propagates on tight arcs.
class MixBuilder {
    using Depth = uint8_t;
    struct Info {
        Node parent;
        Edge incoming, support;
        Depth depth;
    };
    struct State {
        Node epoch;
        Edge lost;
        Depth distance;
    };
    const Graph& g;
    std::vector<Node> rank, nodes, tight, ordered, slot, affected;
    std::vector<Edge> offset;
    std::vector<Info> info;
    std::vector<State> state;
    std::array<std::vector<Node>,max_hops+1> buckets;

    template<bool Measure>
    void collect(Node source,int cap,ConstructStats* p) {
        const auto& out=g.side[1];
        nodes.assign(1,source);
        rank[source]=0;
        info.assign(1,{0,0,0,0});
        tight.clear();
        offset.assign(1,0);
        Node start=0;
        for (int d=1;d<=cap && start<nodes.size();++d) {
            const Node end=nodes.size();
            for (Node i=start;i<end;++i) {
                Node u=nodes[i];
                if constexpr (Measure) p->scans+=out.degree(u);
                for (Edge j=out.offsets[u];j<out.offsets[u+1];++j) {
                    Node v=out.neighbors[j];
                    Node& r=rank[v];
                    if (r<end) continue;
                    if (r==UINT32_MAX) {
                        r=nodes.size();
                        nodes.push_back(v);
                        info.push_back({i,j,1,Depth(d)});
                    } else ++info[r].support;
                    tight.push_back(r);
                }
                offset.push_back(tight.size());
            }
            start=end;
        }
    }

    template<int Mode,bool Measure>
    RankRow solve(Node source,int cap,ConstructStats* p) {
        const auto& out=g.side[1];
        const auto& in=g.side[0];
        const Node n=nodes.size();
        const bool sparse=RankRow::sparse(g.n,n);
        if (sparse) {
            ordered=nodes;
            std::sort(ordered.begin(),ordered.end());
            slot.resize(n);
            for (Node i=0;i<n;++i) slot[rank[ordered[i]]]=i;
        }
        RankRow result(g,source,cap,sparse ? ordered : nodes,[&](Node v) {
            Milestones m;
            m.first=info[rank[v]].depth;
            return m;
        });
        auto* records=sparse ? result.values.data() : result.packed.rows.data();
        const Node* index=sparse ? slot.data() : nodes.data();
        auto append=[&](Node v,Edge e,int last) {
            auto& m=records[index[v]];
            int j=m.size++;
            while (j && m.edges[j-1]>e) {
                m.edges[j]=m.edges[j-1];
                m.last[j]=m.last[j-1];
                --j;
            }
            m.edges[j]=e;
            m.last[j]=last;
        };

        state.assign(n,{});
        for (Node head=1;head<n;++head) {
            const auto failure=info[head];
            if (failure.support!=1) continue;
            if (failure.depth==cap) {
                append(head,failure.incoming,cap);
                continue;
            }
            // Each newly affected vertex is enqueued at its original BFS level.
            // Terminal vertices have no budget for a detour.
            affected.assign(1,head);
            state[head]={head,1,unreachable};
            uint64_t incoming=0,work=0;
            for (size_t i=0;i<affected.size();++i) {
                Node v=affected[i];
                const bool terminal=info[v].depth+1==cap;
                const auto first=offset[v],end=offset[v+1];
                if constexpr (Mode==0) {
                    incoming+=in.degree(nodes[v]);
                    if (!terminal) work+=end-first;
                }
                if constexpr (Measure) p->extra+=end-first;
                for (Edge j=first;j<end;++j) {
                    Node w=tight[j];
                    auto& a=state[w];
                    if (a.epoch!=head) a={head,0,unreachable};
                    if (++a.lost!=info[w].support) continue;
                    if (terminal) append(w,failure.incoming,cap);
                    else affected.push_back(w);
                }
            }
            const bool push=Mode==1 || (Mode==0 && affected.size()>1 && incoming>work);
            if constexpr (Measure) {
                if (push) ++p->primary;
                else ++p->secondary;
            }
            auto inside=[&](Node r) {
                return r!=UINT32_MAX && state[r].epoch==head && state[r].lost==info[r].support;
            };

            bool unresolved=false;
            for (Node v:affected) {
                const int low=info[v].depth+1;
                auto& best=state[v].distance;
                if (best!=low) {
                    Node t=nodes[v];
                    for (Edge j=in.offsets[t];j<in.offsets[t+1];++j) {
                        if constexpr (Measure) ++p->scans;
                        Node r=rank[in.neighbors[j]];
                        // The failed edge is the only tight arc entering head.
                        if (r==UINT32_MAX || inside(r) || (v==head && r==failure.parent)) continue;
                        best=std::min(best,Depth(info[r].depth+1));
                        if (best==low) break;
                    }
                }
                if (push && best==low && low<cap) {
                    if constexpr (Measure) p->extra+=offset[v+1]-offset[v];
                    for (Edge j=offset[v];j<offset[v+1];++j) {
                        Node w=tight[j];
                        if (inside(w)) state[w].distance=Depth(low+1);
                    }
                }
                // With propagation all +1 repairs are now known at this level.
                const int bound=low+int(push && best>low);
                if (bound<=cap && best>bound) unresolved=true;
                if (best<cap) buckets[best].push_back(v);
            }
            // Tight arcs alone cannot propagate a detour with arbitrary slack.
            // For unresolved labels, relax every internal edge in distance order.
            for (int d=failure.depth+1;d<cap;++d) {
                if (unresolved) for (Node v:buckets[d]) {
                    if (state[v].distance!=d) continue;
                    Node u=nodes[v];
                    if constexpr (Measure) p->scans+=out.degree(u);
                    for (Edge j=out.offsets[u];j<out.offsets[u+1];++j) {
                        Node r=rank[out.neighbors[j]];
                        if (!inside(r) || state[r].distance<=d+1) continue;
                        state[r].distance=Depth(d+1);
                        if (d+1<cap) buckets[d+1].push_back(r);
                    }
                }
                buckets[d].clear();
            }
            for (Node v:affected)
                append(v,failure.incoming,std::min(cap,state[v].distance-1));
        }
        for (Node v:nodes) rank[v]=UINT32_MAX;
        return result;
    }

    template<bool Measure>
    RankRow run(Node s,int h,ConstructStats* p,int mode) {
        collect<Measure>(s,h,p);
        if (mode==1) return solve<1,Measure>(s,h,p);
        if (mode==2) return solve<2,Measure>(s,h,p);
        return solve<0,Measure>(s,h,p);
    }

public:
    explicit MixBuilder(const Graph& graph):g(graph),rank(graph.n,UINT32_MAX) {}
    RankRow build(Node s,int h,ConstructStats* p=nullptr,int mode=0) {
        if (s>=g.n || h<0 || h>max_hops || mode<0 || mode>2)
            throw std::out_of_range("invalid local repair parameters");
        return p ? run<true>(s,h,p,mode) : run<false>(s,h,p,mode);
    }
};
}
