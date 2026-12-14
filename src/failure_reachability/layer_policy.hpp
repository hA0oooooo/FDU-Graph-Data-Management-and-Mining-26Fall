#pragma once
#include "radius.hpp"

namespace failure_reach {

// A complete shortest-path prefix. Construction is explicit so the policy
// can defer a pending expansion until the next unresolved request.
class LayerPrefix {
    struct Entry { Node vertex, parent; Edge unique; uint8_t dist,level; };
    const Graph& g;
    IdMap id;
    std::vector<Entry> rows;
    size_t start=0;
    uint64_t next,spent=0;
    int h=0;

    Node lca(Node a,Node b)const {
        while(rows[a].level>rows[b].level)a=rows[a].parent;
        while(rows[b].level>rows[a].level)b=rows[b].parent;
        while(a!=b){a=rows[a].parent;b=rows[b].parent;}
        return a;
    }
public:
    LayerPrefix(const Graph& graph,Node s,int initial):g(graph),next(g.side[1].degree(s)) {
        id.add(s,0);
        rows.push_back({s,0,UINT32_MAX,0,0});
        if(!next)h=max_hops;
        while(h<initial && can_grow())extend();
    }
    int radius() const { return h; }
    int last_nonempty() const { return rows.back().dist; }
    uint64_t next_cost() const { return next; }
    uint64_t work() const { return spent; }
    bool can_grow() const { return h<max_hops && spent+next<=65536; }
    bool contains(Node t) const { return id.get(t)!=UINT32_MAX; }
    unsigned probe_budget() const { return std::min<uint64_t>(4096,2*next+16); }

    void extend() {
        if(!can_grow())return;
        const auto& out=g.side[1];
        const size_t end=rows.size();
        spent+=next;
        next=0;
        ++h;
        for(;start<end;++start) {
            Node u=rows[start].vertex;
            for(Edge j=out.offsets[u];j<out.offsets[u+1];++j) {
                Node v=out.neighbors[j],x=id.get(v);
                if(x==UINT32_MAX) {
                    id.add(v,rows.size());
                    rows.push_back({v,Node(start),j,uint8_t(h),0});
                    next+=out.degree(v);
                } else if(rows[x].dist==h) {
                    rows[x].unique=UINT32_MAX;
                    rows[x].parent=lca(rows[x].parent,start);
                }
            }
        }
        for(size_t i=end;i<rows.size();++i)rows[i].level=rows[rows[i].parent].level+1;
        if(!next)h=max_hops;
    }

    // Distinguish a missing target (-2) from a known but damaged one (-1).
    int lookup(Node t,Edge e,int k) const {
        Node x=id.get(t);
        if(x==UINT32_MAX)return k<=h?0:-2;
        int d=rows[x].dist;
        if(d>k)return 0;
        for(;x;x=rows[x].parent)if(rows[x].unique==e)return d==k?0:-1;
        return 1;
    }
    int decide(Node t,Edge e,int k) const { return std::max(-1,lookup(t,e,k)); }
    size_t bytes() const { return sizeof(*this)+id.bytes()+rows.capacity()*sizeof(Entry); }
};

struct LayerTrace {
    uint64_t scans=0, probes=0, fallback=0;
    uint64_t credit_root=0, credit_boundary=0, credit_tight=0;
    uint64_t next_cost=0, depth=0, blocked=0, last_nonempty=0;
};

class Layer {
    const Graph& g;
    LayerPrefix idx;
    SparseSearch search;
    int mode,lambda,cap;
    bool immediate;
    uint64_t balance=0;
    struct Saved { unsigned boundary=0,tight=0; };

    // A parent's interval includes its descendants. Replacing their sum by
    // this interval does not include the incoming edge read by its caller.
    template<int Evidence>
    int visit(const Query& q,Node x,int j,bool missing,unsigned& left,Saved& saved) const {
        const unsigned before=left;
        bool skip=x==q.v;
        const auto& in=g.side[0];
        Saved children;
        int answer=0;
        bool tight=false;
        for(Edge i=in.offsets[x];i<in.offsets[x+1];++i) {
            if(!left)return -1;
            --left;
            Node y=in.neighbors[i];
            if(skip && y==q.u){skip=false;continue;}
            int v=idx.lookup(y,q.failed,j-1);
            if(v==1) {
                // x is outside, y is inside and y->x survives; hence y is
                // in the last complete layer and its shortest path survives.
                tight=missing;
                answer=1;
                break;
            }
            if(v<0) {
                answer=visit<Evidence>(q,y,j-1,v==-2,left,children);
                if(answer<0)return -1;
                if(answer==1)break;
            }
        }
        if constexpr(Evidence>=3) {
            bool boundary=missing && j==idx.radius()+1;
            saved.boundary+=boundary?before-left:children.boundary;
            if constexpr(Evidence>=4)
                saved.tight+=boundary || tight?before-left:children.tight;
        }
        return answer;
    }

    bool ready()const { return idx.can_grow() && balance>=lambda*idx.next_cost(); }
    void grow(){idx.extend();balance=0;}
public:
    // -1 fixed, 0 all scans, 1 finished work, 2 root, 3 boundary, 4 tight.
    Layer(const Graph& graph,Node s,int initial,int mode,int lambda,int cap,bool immediate=false)
        :g(graph),idx(g,s,initial),search(g),mode(mode),lambda(lambda),cap(cap),immediate(immediate){}
    const LayerPrefix& prefix()const {return idx;}
    int radius()const {return idx.radius();}
    uint64_t work()const {return idx.work();}
    uint64_t credit()const {return balance;}
    size_t bytes()const {
        return sizeof(*this)-sizeof(idx)-sizeof(search)+idx.bytes()+search.bytes();
    }
    bool allows(const Query& q,LayerTrace* tr=nullptr) {
        auto record=[&] {
            *tr={};
            tr->depth=radius();
            tr->next_cost=idx.next_cost();
            tr->last_nonempty=idx.last_nonempty();
        };
        if(tr)record();
        int ans=idx.lookup(q.t,q.failed,q.k);
        if(ans>=0)return ans;
        if(g.side[1].degree(q.s)==unsigned(q.s==q.u) ||
           g.side[0].degree(q.t)==unsigned(q.t==q.v)) {
            if(tr)tr->blocked=1;
            return false;
        }
        if(mode>=0 && !immediate && ready()) {
            grow();
            if(tr)record();
            ans=idx.lookup(q.t,q.failed,q.k);
            if(ans>=0)return ans;
        }
        const bool missing=ans==-2;
        const unsigned budget=cap==-2?idx.probe_budget():unsigned(cap);
        unsigned left=budget;
        Saved saved;
        if(tr || mode==4)ans=visit<4>(q,q.t,q.k,missing,left,saved);
        else if(mode==3)ans=visit<3>(q,q.t,q.k,missing,left,saved);
        else ans=visit<0>(q,q.t,q.k,missing,left,saved);

        const bool aborted=ans<0;
        if(aborted)ans=search.run(q);
        const uint64_t probes=budget-left, scans=probes+(aborted?search.scans:0);
        const uint64_t root=missing && q.k==radius()+1?scans:0;
        // No savings from interrupted subtrees: their scans could be
        // replaced by other scans up to the same cap before falling back.
        const uint64_t boundary=aborted?root:saved.boundary;
        const uint64_t tight=aborted?root:saved.tight;
        if(tr) {
            tr->scans=scans;
            tr->probes=probes;
            tr->fallback=aborted;
            tr->credit_root=root;
            tr->credit_boundary=boundary;
            tr->credit_tight=tight;
        }
        if(mode>=0 && idx.can_grow()) {
            balance+=mode==0?scans:mode==1?(aborted?scans-probes:scans):
                     mode==2?root:mode==3?boundary:tight;
            if(immediate && ready())grow();
        }
        return ans;
    }
};
}

