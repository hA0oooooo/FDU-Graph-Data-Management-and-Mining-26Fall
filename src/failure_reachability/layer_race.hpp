#pragma once

#include "radius.hpp"

namespace failure_reach {
struct RaceTrace {
    Count scans=0, probes=0, fallback=0;
    Count credit_root=0, credit_boundary=0, credit_tight=0, blocked=0;
};

// Pause before the next adjacency read. Exhausted frames and completed
// BFS layers are retired even if the last read used the entire block.
class LayerRace {
    const Graph& g;
    IdMap seen;
    std::array<std::vector<Node>,2> front;
    std::vector<Node> next;

    struct Reverse {
        struct Frame {
            Node x;
            Edge cursor;
            bool skip;
            Count start,prior;
        };
        Frame stack[max_hops];
        int top=-1;
        Count scans=0, boundary=0, tight=0;

        void push(const Query& q,const khop::Adjacency& in,Node x) {
            stack[++top]={x,in.offsets[x],x==q.v,scans,boundary};
        }
        int advance(const Query& q,const khop::Adjacency& in,const auto& index,int h,
                    unsigned budget,RaceTrace* tr,auto& observe) {
            while(top>=0) {
                auto& f=stack[top];
                const int j=q.k-top;
                if(f.cursor==in.offsets[f.x+1]) {
                    if(tr && j==h+1 && !index.contains(f.x))boundary+=scans-f.start;
                    --top;
                    continue;
                }
                if(!budget)return -1;
                --budget;
                observe(0,f.cursor,true);
                Node y=in.neighbors[f.cursor++];
                ++scans;
                if(f.skip && y==q.u){f.skip=false;continue;}
                int a=index.decide(y,q.failed,j-1);
                if(a<0)push(q,in,y);
                else if(a) {
                    // A surviving arc from the prefix to an outside vertex
                    // must come from depth h. All ancestors now return true.
                    if(tr) {
                        if(j==h+1 && !index.contains(f.x))boundary+=scans-f.start;
                        tight=boundary;
                        // The subtree of a direct tight hit may contain
                        // earlier boundary hits. Only disjoint spans count.
                        if(j>h+1 && !index.contains(f.x))tight=scans-f.start+f.prior;
                        for(int i=top-1;i>=0;--i) {
                            if(q.k-i==h+1 && !index.contains(stack[i].x)) {
                                boundary+=scans-stack[i].start;
                                tight=boundary;
                            }
                        }
                    }
                    return 1;
                }
            }
            tight=boundary;
            return 0;
        }
    };

    struct Bi {
        Count scans=0, work[2]{};
        size_t pos=0;
        int remaining=0;
        unsigned dir=0;
        bool skip=false;
        Edge cursor=0;
    };

    void start(const Query& q,Bi& b) {
        seen.clear();
        seen.add(q.t,0);
        seen.add(q.s,1);
        front[0].assign(1,q.t);
        front[1].assign(1,q.s);
        b.work[0]=g.side[0].degree(q.t);
        b.work[1]=g.side[1].degree(q.s);
        b.remaining=q.k;
        b.pos=front[0].size(); // first layer has not yet been selected
    }

    int advanceBi(const Query& q,Bi& b,unsigned budget,auto& observe) {
        while(true) {
            if(b.pos==front[b.dir].size()) {
                if(b.remaining!=q.k)front[b.dir].swap(next);
                if(!b.remaining)return 0;
                --b.remaining;
                b.dir=b.work[0]<b.work[1]?0:1;
                if(!b.work[b.dir])return 0;
                b.work[b.dir]=0;
                next.clear();
                b.pos=0;
                const Node x=front[b.dir][0];
                b.cursor=g.side[b.dir].offsets[x];
                b.skip=!b.dir && x==q.v;
            }
            const auto& adj=g.side[b.dir];
            const auto& vertices=front[b.dir];
            if(b.cursor==adj.offsets[vertices[b.pos]+1]) {
                if(++b.pos<vertices.size()) {
                    Node x=vertices[b.pos];
                    b.cursor=adj.offsets[x];
                    b.skip=!b.dir && x==q.v;
                }
                continue;
            }
            if(!budget)return -1;
            --budget;
            observe(b.dir,b.cursor,false);
            Edge e=b.cursor++;
            ++b.scans;
            Node y=adj.neighbors[e];
            if(b.dir && e==q.failed)continue;
            if(b.skip && y==q.u){b.skip=false;continue;}
            Node side=seen.get(y);
            if(side==1-b.dir)return 1;
            if(side!=UINT32_MAX || !b.remaining)continue;
            seen.add(y,b.dir);
            next.push_back(y);
            b.work[b.dir]+=adj.degree(y);
        }
    }
public:
    explicit LayerRace(const Graph& graph):g(graph){}
    size_t bytes()const{
        return sizeof(*this)+seen.bytes()+sizeof(Node)*(front[0].capacity()+front[1].capacity()+next.capacity());
    }

    bool observed(const Query& q,const auto& prefix,unsigned block,RaceTrace* tr,
                  bool reverse_first,int h,auto observe) {
        assert(block>0);
        if(tr)*tr={};
        int a=prefix.decide(q.t,q.failed,q.k);
        if(a>=0)return a;
        if(g.side[1].degree(q.s)==unsigned(q.s==q.u) ||
           g.side[0].degree(q.t)==unsigned(q.t==q.v)) {
            if(tr)tr->blocked=1;
            return false;
        }
        Reverse r;
        Bi b;
        r.push(q,g.side[0],q.t);
        bool reverse=reverse_first;
        while(true) {
            if(reverse)a=r.advance(q,g.side[0],prefix,h,block,tr,observe);
            else {
                if(!b.scans)start(q,b);
                a=advanceBi(q,b,block,observe);
            }
            if(a>=0)break;
            reverse=!reverse;
        }
        if(tr) {
            tr->scans=r.scans+b.scans;
            tr->probes=r.scans;
            tr->fallback=!reverse;
            if(q.k==h+1 && !prefix.contains(q.t))
                tr->credit_root=tr->credit_boundary=tr->credit_tight=tr->scans;
            else if(reverse) {
                tr->credit_boundary=r.boundary;
                tr->credit_tight=r.tight;
            }
        }
        return a;
    }

    bool allows(const Query& q,const auto& prefix,unsigned block,RaceTrace* tr=nullptr,
                bool reverse_first=true,int h=0) {
        return observed(q,prefix,block,tr,reverse_first,h,[](unsigned,Edge,bool){});
    }
};
}

