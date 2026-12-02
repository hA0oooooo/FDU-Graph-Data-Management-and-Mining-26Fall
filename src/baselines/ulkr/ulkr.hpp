#pragma once
#include "../../radius/graph.hpp"
#include "../cover/label_row.hpp"
#include <iostream>

namespace ulkr {
using khop::Graph;
using khop::Node;

// The only edge label is always allowed. Earlier hub IDs are stored as rank deltas.
class TwoHop {
public:
    std::array<std::vector<Label>,2> rows;
    TwoHop(const Graph& g,const std::vector<Node>& order,int alpha_tenths,bool progress=false) {
        for(auto& side:rows) side.resize(g.n);
        std::vector<Node> queue(g.n);
        constexpr int far = std::numeric_limits<int>::max();
        std::vector<int> root_leg(g.n,far),depth(g.n);
        std::vector<uint64_t> seen(g.n);
        for(Node rank=0;rank<g.n;++rank) {
            if(progress && (rank==0 || rank==64 || rank==256 || rank==1024 || rank%8192==0))
                std::cerr<<"upper roots "<<rank<<'/'<<g.n<<'\n';
            Node root=order[rank];
            for(int dir=1;dir>=0;--dir) {
                const auto& adj=g.side[dir];
                const auto& root_row=rows[1-dir][root];
                for(Cursor c(root_row);c.next() && Node(c.rank)<rank;)
                    root_leg[c.rank]=c.distance;
                uint64_t stamp=uint64_t(rank)*2+dir+1;
                size_t last=1;
                queue[0]=root;
                seen[root]=stamp;
                depth[root]=0;
                for(size_t i=0;i<last;++i) {
                    Node u=queue[i];
                    int d=depth[u];
                    int64_t threshold=int64_t(d)*alpha_tenths/10;
                    bool covered=false;
                    for(Cursor c(rows[dir][u]);c.next() && Node(c.rank)<rank;) {
                        if(root_leg[c.rank]!=far && int64_t(root_leg[c.rank])+c.distance<=threshold) {
                            covered=true; break;
                        }
                    }
                    if(covered) continue;
                    rows[dir][u].append(rank,d);
                    for(auto j=adj.offsets[u];j<adj.offsets[u+1];++j) {
                        Node v=adj.neighbors[j];
                        if(seen[v]!=stamp) {
                            seen[v]=stamp; depth[v]=d+1; queue[last++]=v;
                        }
                    }
                }
                for(Cursor c(root_row);c.next() && Node(c.rank)<rank;) root_leg[c.rank]=far;
            }
        }
    }
    TwoHop(std::vector<Label>&& out,std::vector<Label>&& in):rows{std::move(out),std::move(in)} {}
    bool within(Node s,Node t,int k) const {
        if(s==t) return k>=0;
        if(k<=0) return false;
        Cursor a(rows[0][s]),b(rows[1][t]);
        bool l=a.next(),r=b.next();
        while(l && r) {
            if(a.rank<b.rank) l=a.next();
            else if(a.rank>b.rank) r=b.next();
            else {
                if(a.distance<=k-b.distance) return true;
                l=a.next(); r=b.next();
            }
        }
        return false;
    }
    std::pair<uint64_t,uint64_t> bytes() const {
        uint64_t packed=0,allocated=0;
        for(const auto& side:rows) {
            allocated+=side.capacity()*sizeof(Label);
            for(const auto& row:side) {
                packed+=row.bytes.size(); allocated+=row.bytes.capacity();
            }
        }
        return {packed,allocated};
    }
};
inline std::vector<Node> degree_order(const Graph& g) {
    std::vector<Node> order(g.n); std::iota(order.begin(),order.end(),0);
    auto degree=[&](Node v){return uint64_t(g.side[0].degree(v))+g.side[1].degree(v);};
    std::sort(order.begin(),order.end(),[&](Node a,Node b){
        auto da=degree(a),db=degree(b);
        return da!=db?da>db:a<b;
    });
    return order;
}

class Solver {
    const Graph& g;
    std::vector<Node> seen,queue;
    Node epoch=0;
public:
    TwoHop upper,lower;
    Solver(const Graph& graph,const std::vector<Node>& order):g(graph),seen(g.n),
        upper(g,order,17),lower(g,order,10) {}
    Solver(const Graph& graph,TwoHop&& up,TwoHop&& lo):g(graph),seen(g.n),
        upper(std::move(up)),lower(std::move(lo)) {}
    bool query(const khop::Query& q) {
        if(q.s==q.t) return true;
        if(q.k==0 || !g.side[1].degree(q.s) || !g.side[0].degree(q.t)) return false;
        if(++epoch==0) {std::fill(seen.begin(),seen.end(),0); ++epoch;}
        queue.assign(1,q.s); seen[q.s]=epoch;
        size_t head=0;
        const auto& adj=g.side[1];
        for(int d=1;d<=q.k && head<queue.size();++d) {
            size_t end=queue.size();
            while(head<end) {
                Node u=queue[head++];
                for(auto j=adj.offsets[u];j<adj.offsets[u+1];++j) {
                    Node v=adj.neighbors[j];
                    if(v==q.t) return true;
                    if(seen[v]==epoch) continue;
                    seen[v]=epoch;
                    if(upper.within(v,q.t,q.k-d)) return true;
                    if(lower.within(v,q.t,q.k-d)) queue.push_back(v);
                }
            }
        }
        return false;
    }
};
}
