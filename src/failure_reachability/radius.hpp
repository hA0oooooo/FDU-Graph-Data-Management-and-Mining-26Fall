#pragma once
#include "adaptive.hpp"

namespace failure_reach {

// Open addressing with a list of occupied slots. Reset and storage scale
// with the explored set, without clearing a graph-sized array per query.
class IdMap {
    struct Pair { Node key=UINT32_MAX,value=0; };
    std::vector<Pair> slots;
    std::vector<Node> occupied;
    size_t locate(Node u) const {
        size_t i=(uint64_t(u)*11400714819323198485ull >> 32)&(slots.size()-1);
        while(slots[i].key!=UINT32_MAX && slots[i].key!=u)i=(i+1)&(slots.size()-1);
        return i;
    }
public:
    Node get(Node u)const {
        if(slots.empty())return UINT32_MAX;
        auto& p=slots[locate(u)];
        return p.key==u?p.value:UINT32_MAX;
    }
    void add(Node u,Node v){
        if(2*occupied.size()>=slots.size()){
            auto old=std::move(slots);
            slots.assign(std::max<size_t>(16,2*old.size()),Pair{});
            for(auto& i:occupied){
                Pair p=old[i];
                i=locate(p.key);
                slots[i]=p;
            }
        }
        auto index=locate(u);
        slots[index]={u,v};
        occupied.push_back(index);
    }
    void clear(){
        // Erasing a key in place would break a later colliding lookup.
        for(Node i:occupied)slots[i].key=UINT32_MAX;
        occupied.clear();
    }
    size_t bytes()const{return slots.capacity()*sizeof(Pair)+occupied.capacity()*sizeof(Node);}
};

class SparseSearch {
    const Graph& g;
    IdMap visited;
    std::array<std::vector<Node>,2> frontier;
    std::vector<Node> next;
public:
    uint64_t scans=0;
    explicit SparseSearch(const Graph& graph):g(graph){}
    bool run(const Query& q,bool=true){
        scans=0;
        if(q.s==q.t)return true;
        visited.clear();
        visited.add(q.t,0);
        visited.add(q.s,1);
        frontier[0].assign(1,q.t);
        frontier[1].assign(1,q.s);
        Count work[2]={g.side[0].degree(q.t),g.side[1].degree(q.s)};
        for(int n=0;n<q.k;++n){
            unsigned dir=work[0]<work[1]?0:1;
            if(!work[dir])return false;
            const auto& adj=g.side[dir];
            next.clear();
            work[dir]=0;
            for(Node u:frontier[dir]){
                bool skip=!dir && u==q.v;
                for(Edge j=adj.offsets[u];j<adj.offsets[u+1];++j){
                    ++scans;
                    Node v=adj.neighbors[j];
                    if(dir && j==q.failed)continue;
                    if(skip && v==q.u){skip=false;continue;}
                    Node side=visited.get(v);
                    if(side==1-dir)return true;
                    if(side!=UINT32_MAX || n+1==q.k)continue;
                    visited.add(v,dir);
                    next.push_back(v);
                    work[dir]+=adj.degree(v);
                }
            }
            frontier[dir].swap(next);
        }
        return false;
    }
    size_t bytes()const{
        return sizeof(*this)+visited.bytes()+4*(frontier[0].capacity()+frontier[1].capacity()+next.capacity());
    }
};

class RadiusPrefix {
    struct Record { Node vertex,parent; Edge link; uint8_t distance,depth; };
    const Graph& g;
    IdMap id;
    std::vector<Record> rows;
    uint64_t next_cost,credit=0;
    size_t start=0;
    int max_depth;
    bool grow;
    Node lca(Node a,Node b)const{
        while(rows[a].depth>rows[b].depth)a=rows[a].parent;
        while(rows[b].depth>rows[a].depth)b=rows[b].parent;
        while(a!=b){a=rows[a].parent;b=rows[b].parent;}
        return a;
    }
    void extend(){
        const auto& out=g.side[1];
        while(radius<max_depth && next_cost<=credit && work+next_cost<=65536){
            const size_t end=rows.size();
            credit-=next_cost;
            work+=next_cost;
            next_cost=0;
            ++radius;
            for(;start<end;++start){
                Node u=rows[start].vertex;
                for(Edge e=out.offsets[u];e<out.offsets[u+1];++e){
                    Node v=out.neighbors[e],r=id.get(v);
                    if(r==UINT32_MAX){
                        id.add(v,rows.size());
                        rows.push_back({v,Node(start),e,uint8_t(radius),0});
                        next_cost+=out.degree(v);
                    } else if(rows[r].distance==radius){
                        rows[r].link=UINT32_MAX;
                        rows[r].parent=lca(rows[r].parent,start);
                    }
                }
            }
            for(size_t j=end;j<rows.size();++j)rows[j].depth=rows[rows[j].parent].depth+1;
            if(end==rows.size()){radius=max_depth;break;}
        }
    }
public:
    int radius=0;
    uint64_t work=0,paid=0;
    RadiusPrefix(const Graph& graph,Node s,int h,int requested):g(graph),next_cost(g.side[1].degree(s)),
        max_depth(requested<0?h:std::min(requested,h)),grow(requested<0){
        rows.push_back({s,0,UINT32_MAX,0,0});
        id.add(s,0);
        if(!grow){credit=65536;extend();}
    }
    unsigned probe_budget() const {
        return std::min<uint64_t>(4096,2*next_cost+16);
    }
    void advance(uint64_t scans){
        if(!grow)return;
        credit+=(paid%4+scans)/4;
        paid+=scans;
        if(radius<max_depth && next_cost<=credit)extend();
    }
    int decide(Node t,Edge e,int k)const{
        Node x=id.get(t);
        if(x==UINT32_MAX)return k<=radius?0:-1;
        if(rows[x].distance>k)return 0;
        int d=rows[x].distance;
        for(;x;x=rows[x].parent)if(rows[x].link==e)return k==d?0:-1;
        return 1;
    }
    size_t bytes() const {return sizeof(*this)+id.bytes()+rows.capacity()*sizeof(Record);}
};
using Radius=Budgeted<RadiusPrefix,SparseSearch>;
}
