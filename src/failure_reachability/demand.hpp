#pragma once
#include "algorithm.hpp"

namespace failure_reach {
// Immediate dominators of the shortest-path DAG. Finalize one BFS layer
// before reading any child as a predecessor of the following layer.
class FirstArrival {
    std::vector<Node> parent;
    std::vector<Edge> link;
    std::vector<uint8_t> distance;
public:
    FirstArrival(const Graph& g,Node s,int h):parent(g.n),link(g.n,UINT32_MAX),distance(g.n,unreachable){
        std::vector<uint8_t> depth(g.n);
        std::vector<Node> order{s};
        parent[s]=s;
        distance[s]=0;
        const auto& out=g.side[1];
        for(size_t i=0;i<order.size();++i){
            Node u=order[i];
            if(distance[u]==h)break;
            if(u!=s)depth[u]=depth[parent[u]]+1;
            for(Edge e=out.offsets[u];e<out.offsets[u+1];++e){
                Node v=out.neighbors[e];
                if(distance[v]==unreachable){
                    parent[v]=u;
                    link[v]=e;
                    distance[v]=distance[u]+1;
                    order.push_back(v);
                } else if(distance[v]==distance[u]+1){
                    Node a=u,b=parent[v];
                    while(depth[a]>depth[b])a=parent[a];
                    while(depth[b]>depth[a])b=parent[b];
                    while(a!=b){a=parent[a];b=parent[b];}
                    parent[v]=a;
                    link[v]=UINT32_MAX;
                }
            }
        }
    }
    // -1 denotes a genuinely unresolved threshold.
    int decide(Node t,Edge e,int k) const {
        if(distance[t]>k)return 0;
        for(Node x=t;distance[x];x=parent[x])
            if(link[x]==e)return k==distance[t]?0:-1;
        return 1;
    }
    size_t bytes() const {
        return sizeof(*this)+distance.capacity()+sizeof(Node)*parent.capacity()+sizeof(Edge)*link.capacity();
    }
};

struct DemandStats { Count roots=0,expanded=0,scans=0,hits=0,shared=0; };

// One instance per source. A slot certifies “no through lo” and “yes from hi”.
// A collision only evicts knowledge. Never hold a slot reference across recursion.
class Demand {
    struct Slot { Edge edge=UINT32_MAX; Node target=0; int8_t lo=-1,hi=max_hops+1; };
    const Graph& g;
    FirstArrival first;
    std::vector<Slot> cache;
    Slot& lookup(Node t,Edge e) {
        auto& x=cache[(uint64_t(e)*2654435761u+t)%cache.size()];
        if(x.edge!=e || x.target!=t)x={e,t};
        return x;
    }
    template<bool Stats>
    bool solve(Node t,int k,const Query& q,DemandStats* stats) {
        int answer=first.decide(t,q.failed,k);
        if(answer>=0)return answer;
        if constexpr(Stats) stats->roots+=t==q.t && k==q.k;
        if(!cache.empty() && (subproblems || k==q.k)){
            auto& a=lookup(t,q.failed);
            if(k<=a.lo || k>=a.hi){
                if constexpr(Stats){++stats->hits;stats->shared+=t!=q.t;}
                return k>=a.hi;
            }
        }
        if constexpr(Stats)++stats->expanded;
        bool yes=false,skip=t==q.v;
        const auto& in=g.side[0];
        for(Edge i=in.offsets[t];i<in.offsets[t+1];++i){
            if constexpr(Stats)++stats->scans;
            Node u=in.neighbors[i];
            if(skip && u==q.u){skip=false;continue;}
            if(solve<Stats>(u,k-1,q,stats)){yes=true;break;}
        }
        if(!cache.empty() && (subproblems || k==q.k)){
            auto& a=lookup(t,q.failed);
            if(yes)a.hi=std::min<int>(a.hi,k);
            else a.lo=std::max<int>(a.lo,k);
        }
        return yes;
    }
    bool subproblems;
public:
    Demand(const Graph& graph,Node s,int h,size_t slots=4096,bool share=true):
        g(graph),first(graph,s,h),cache(slots),subproblems(share) {}
    bool allows(const Query& q,DemandStats* stats=nullptr) {
        return stats?solve<true>(q.t,q.k,q,stats):solve<false>(q.t,q.k,q,nullptr);
    }
    size_t bytes() const {return sizeof(*this)-sizeof(first)+first.bytes()+cache.capacity()*sizeof(Slot);}
};
}
