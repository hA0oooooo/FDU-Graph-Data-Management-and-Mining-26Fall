#pragma once
#include "rank.hpp"

namespace failure_reach {
// Edge-set adaptation of EVE's change frontier. Retain each distinct set
// instead of assigning a last layer to each edge during propagation.
struct Snapshots {
    struct Version { Certificate set; unsigned char layer; size_t previous; };
    static constexpr size_t none=SIZE_MAX;
    std::vector<size_t> head;
    std::vector<Version> history;
    std::vector<Node> reached;
    explicit Snapshots(const Graph& g, Node s,int cap):head(g.n,none) {
        const auto& out=g.side[1];
        std::vector<Node> active{s},touched;
        std::vector<unsigned> slot(g.n);
        std::vector<Certificate> next;
        history.push_back({{{},0},0,none});
        head[s]=0;
        reached.push_back(s);
        for(int k=1;k<=cap && !active.empty();++k){
            for(Node u:active){
                const auto& pred=history[head[u]].set;
                for(Edge e=out.offsets[u];e<out.offsets[u+1];++e){
                    Node v=out.neighbors[e];
                    if(!slot[v]){
                        touched.push_back(v);
                        next.push_back(head[v]==none?Certificate{}:history[head[v]].set);
                        slot[v]=next.size();
                    }
                    merge(next[slot[v]-1],pred,e);
                }
            }
            active.clear();
            for(Node v:touched){
                auto& state=next[slot[v]-1];
                slot[v]=0;
                if(head[v]==none) reached.push_back(v);
                else if(history[head[v]].set.size==state.size) continue;
                history.push_back({state,uint8_t(k),head[v]});
                head[v]=history.size()-1;
                active.push_back(v);
            }
            touched.clear();
            next.clear();
        }
    }
    bool allows(const Query& q) const {
        size_t p=head[q.t];
        while(p!=none && history[p].layer>q.k) p=history[p].previous;
        return p!=none && !history[p].set.has(q.failed);
    }
    size_t bytes() const {
        return sizeof(*this)+head.capacity()*sizeof(size_t)+history.capacity()*sizeof(Version)
            +reached.capacity()*sizeof(Node);
    }
    RankRow encode(const Graph& g,Node s,int cap) {
        if(RankRow::sparse(g.n,reached.size()))std::sort(reached.begin(),reached.end());
        return RankRow(g,s,cap,reached,[&](Node t){
            Milestones m;
            int end=cap;
            for(size_t p=head[t];p!=none;p=history[p].previous){
                const auto& h=history[p];
                for(int j=0;j<h.set.size;++j){
                    Edge e=h.set.edges[j];
                    if(std::find(m.edges.begin(),m.edges.begin()+m.size,e)!=m.edges.begin()+m.size)continue;
                    m.edges[m.size]=e;
                    m.last[m.size++]=end;
                }
                m.first=h.layer;
                end=h.layer-1;
            }
            return m;
        });
    }
};
}
