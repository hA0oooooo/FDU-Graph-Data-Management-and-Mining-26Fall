#pragma once
#include "demand.hpp"
#include <optional>

namespace failure_reach {

// A reverse BFS need only expand vertices for which the shortest-path
// dominator test cannot decide. First visit leaves the most remaining hops.
class ReverseBFS {
    const Graph& g;
    FirstArrival first;
    std::vector<uint32_t> seen;
    std::vector<Node> queue;
    uint32_t stamp=0;
public:
    ReverseBFS(const Graph& graph,Node s,int h):g(graph),first(g,s,h),seen(g.n){}
    bool allows(const Query& q) {
        int a=first.decide(q.t,q.failed,q.k);
        if(a>=0)return a;
        if(!++stamp){std::fill(seen.begin(),seen.end(),0);++stamp;}
        seen[q.t]=stamp;
        queue.assign(1,q.t);
        const auto& in=g.side[0];
        size_t i=0;
        for(int k=q.k-1;k>=0 && i<queue.size();--k){
            size_t end=queue.size();
            for(;i<end;++i){
                Node t=queue[i];
                bool skip=t==q.v;
                for(Edge j=in.offsets[t];j<in.offsets[t+1];++j){
                    Node u=in.neighbors[j];
                    if(skip && u==q.u){skip=false;continue;}
                    if(seen[u]==stamp)continue;
                    seen[u]=stamp;
                    int answer=first.decide(u,q.failed,k);
                    if(answer==1)return true;
                    if(answer<0)queue.push_back(u);
                }
            }
        }
        return false;
    }
    size_t bytes() const {
        return sizeof(*this)-sizeof(first)+first.bytes()+4*(seen.capacity()+queue.capacity());
    }
};

struct AdaptiveStats {
    Count unresolved=0,blocked=0,hits=0,scans=0,fallback=0,abandoned=0,writes=0,rejected=0;
};

template<class Prefix,class Backup>
class Budgeted {
    struct Slot {
        Edge edge=UINT32_MAX;
        Node target=0;
        int8_t lo=-1,hi=7;
        uint16_t weight=0;
    };
    static constexpr int unknown=-1;
    const Graph& g;
    Prefix first;
    std::vector<Slot> table;
    int limit;
    bool selective;
    std::optional<Backup> fallback;

    size_t index(Edge e,Node v) const {
        return (uint64_t(e)*2654435761u+v)%table.size();
    }
    template<bool CountWork>
    void remember(Edge e,Node t,int k,int answer,unsigned cost,AdaptiveStats* stats){
        if(table.empty())return;
        auto& x=table[index(e,t)];
        auto price=uint16_t(std::min(65535u,cost+1));
        if(x.edge!=e || x.target!=t){
            if(selective && x.weight>price){
                x.weight/=2;
                if constexpr(CountWork)++stats->rejected;
                return;
            }
            x={e,t};
        }
        if(answer)x.hi=std::min<int>(x.hi,k);
        else x.lo=std::max<int>(x.lo,k);
        x.weight=std::max(x.weight,price);
        if constexpr(CountWork)++stats->writes;
    }

    template<bool CountWork>
    int visit(const Query& q,Node t,int k,unsigned& left,AdaptiveStats* stats) {
        if(!table.empty()){
            auto& x=table[index(q.failed,t)];
            if(x.edge==q.failed && x.target==t && (k<=x.lo || k>=x.hi)){
                if constexpr(CountWork)++stats->hits;
                if(selective)x.weight=uint16_t(std::min(65535,2*int(x.weight)));
                return k>=x.hi;
            }
        }
        const auto& in=g.side[0];
        const unsigned before=left;
        bool skip=t==q.v;
        for(Edge j=in.offsets[t];j<in.offsets[t+1];++j){
            if(!left)return unknown;
            --left;
            Node u=in.neighbors[j];
            if(skip && u==q.u){skip=false;continue;}
            int a=first.decide(u,q.failed,k-1);
            if(a==unknown)a=visit<CountWork>(q,u,k-1,left,stats);
            if(a==unknown)return unknown;
            if(a==1){
                remember<CountWork>(q.failed,t,k,1,before-left,stats);
                return 1;
            }
        }
        remember<CountWork>(q.failed,t,k,0,before-left,stats);
        return 0;
    }

    template<bool CountWork>
    bool run(const Query& q,AdaptiveStats* stats) {
        int a=first.decide(q.t,q.failed,q.k);
        if(a!=unknown)return a;
        if constexpr(CountWork)++stats->unresolved;
        unsigned out=g.side[1].degree(q.s)-(q.u==q.s);
        unsigned in=g.side[0].degree(q.t)-(q.v==q.t);
        if(!out || !in){
            if constexpr(CountWork)++stats->blocked;
            return false;
        }
        // A small reachable frontier makes the competing search cheap.
        unsigned budget=limit>=0?unsigned(limit):16*std::min(64u,std::min(in,out));
        if constexpr(requires{first.probe_budget();})
            if(limit==-2)budget=first.probe_budget();
        unsigned left=budget;
        a=visit<CountWork>(q,q.t,q.k,left,stats);
        if constexpr(CountWork)stats->scans+=budget-left;
        if(a!=unknown){
            if constexpr(requires{first.advance(0);})first.advance(budget-left);
            return a;
        }
        if constexpr(CountWork){++stats->fallback;stats->abandoned+=budget-left;}
        if(!fallback)fallback.emplace(g);
        bool yes=fallback->run(q,true);
        if constexpr(requires{first.advance(0);})first.advance(budget+fallback->scans);
        remember<CountWork>(q.failed,q.t,q.k,yes,budget,stats);
        return yes;
    }
public:
    template<class... Args>
    Budgeted(const Graph& graph,Node s,int h,size_t budget_bytes,int cap,bool admit,Args... args):
        g(graph),first(g,s,h,args...),table(budget_bytes/sizeof(Slot)),limit(cap),selective(admit){}
    bool allows(const Query& q,AdaptiveStats* stats=nullptr) {
        return stats?run<true>(q,stats):run<false>(q,nullptr);
    }
    size_t bytes() const {
        return sizeof(*this)-sizeof(first)+first.bytes()+sizeof(Slot)*table.capacity()
            +(fallback?fallback->bytes()-sizeof(Backup):0);
    }
    const Prefix& prefix() const {return first;}
    void reset() requires std::is_same_v<Prefix,FirstArrival> {
        std::fill(table.begin(),table.end(),Slot{});
        fallback.reset();
    }
};
using Adaptive=Budgeted<FirstArrival,Search>;
}
