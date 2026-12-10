#include "../src/failure_reachability/inline_records.hpp"
#include <iostream>
#include <random>
#include <tuple>

using namespace failure_reach;

namespace {
void require(bool ok,const char* problem) {
    if (!ok) throw std::runtime_error(problem);
}

bool same(const Milestones& a,const Milestones& b) {
    if (a.first!=b.first || a.size!=b.size) return false;
    for (unsigned i=0;i<a.size;++i) {
        if (a.edges[i]!=b.edges[i] || a.last[i]!=b.last[i]) return false;
    }
    return true;
}

template<bool In,bool Fuse>
struct Pair {
    using Row=InlineRecordRow<In,Fuse>;
    Row converted,native;

    Pair(const RankRow& fixed,RankBuilder& builder,Node s,int cap)
        :converted(fixed),native(builder.build<true,false,false,false,Row>(s,cap)) {
        require(converted.bytes()==native.bytes(),"native storage mismatch");
        for (Node t=0;t<fixed.nodes;++t) {
            const auto* record=fixed.lookup(t);
            const Milestones absent;
            require(same(record?*record:absent,converted.record(t)) &&
                    same(converted.record(t),native.record(t)),"certificate mismatch");
        }
    }
    void check(const Query& q,bool expected) const {
        require(converted.allows(q)==expected && native.allows(q)==expected,"deletion oracle mismatch");
    }
};

uint64_t exercise(const Graph& graph,int cap) {
    uint64_t checks=0;
    RankBuilder builder(graph);
    const auto& out=graph.side[1];
    for (Node s=0;s<graph.n;++s) {
        const auto row=builder.build(s,cap);
        const std::tuple<Pair<false,false>,Pair<false,true>,Pair<true,false>,Pair<true,true>> variants{
            {row,builder,s,cap},{row,builder,s,cap},{row,builder,s,cap},{row,builder,s,cap}
        };
        for (Edge e=0;e<out.neighbors.size();++e) {
            // Unbounded deletion BFS. Truncation happens only when deciding each query.
            std::vector<int> distance(graph.n,-1);
            std::vector<Node> queue{s};
            distance[s]=0;
            for (size_t i=0;i<queue.size();++i) {
                Node u=queue[i];
                for (Edge j=out.offsets[u];j<out.offsets[u+1];++j) {
                    Node v=out.neighbors[j];
                    if (j!=e && distance[v]<0) {
                        distance[v]=distance[u]+1;
                        queue.push_back(v);
                    }
                }
            }
            for (Node t=0;t<graph.n;++t) for (int k=0;k<=cap;++k) {
                bool expected=distance[t]>=0 && distance[t]<=k;
                Query q{s,t,k,0,0,e};
                require(row.allows(q)==expected,"fixed baseline failed deletion oracle");
                std::apply([&](const auto&... v){(v.check(q,expected),...);},variants);
                ++checks;
            }
        }
    }
    return checks;
}

template<bool In,bool Fuse>
void wide_edges() {
    const Graph fake(4,{{0,1}});
    for (Edge limit:{Edge{1}<<29, (Edge{1}<<29)+1, UINT32_MAX}) {
        Milestones solo,multi,origin;
        solo.first=1;solo.size=1;solo.edges[0]=limit-1;solo.last[0]=2;
        multi.first=2;multi.size=2;multi.edges[0]=0;multi.last[0]=6;
        multi.edges[1]=limit-1;multi.last[1]=3;
        origin.first=0;
        std::array<Milestones,3> record{origin,solo,multi};
        RankRow fixed(fake,0,6,std::vector<Node>{0,1,2},[&](Node v){return record[v];});
        fixed.edge_count=limit; // Test real edge-ID widths without allocating a 2^29-edge CSR.
        InlineRecordRow<In,Fuse> row(fixed);
        const unsigned stored_edges=In?2:3;
        const size_t expected_bytes=stored_edges*((Fuse&&limit<=(Edge{1}<<29))?4:5);
        require(row.interval_bytes()==expected_bytes,"incorrect tail width or inline singleton");
        for (Node v=0;v<4;++v) {
            require(same(row.record(v),v<3?record[v]:Milestones{}),"overflow in decoded ID");
            for (Edge e:{Edge{0},Edge{1},limit-2,limit-1}) for (int k=0;k<=6;++k) {
                Query q{0,v,k,0,0,e};
                require(row.allows(q)==fixed.allows(q),"wide-ID or unsigned range comparison");
            }
        }
        for (const Query& q:std::array<Query,5>{{{0,1,-1,0,0,0},{0,1,7,0,0,0},
                {1,1,2,0,0,0},{0,4,1,0,0,0},{0,1,2,0,0,limit}}}) {
            bool caught=false;
            try { (void)row.allows(q); }
            catch(const std::out_of_range&) { caught=true; }
            require(caught,"out-of-domain query accepted");
        }
    }
}
}
int main() {
    wide_edges<false,false>();wide_edges<false,true>();wide_edges<true,false>();wide_edges<true,true>();
    const Graph fixtures(130,{{0,1},{0,2},{0,2},{1,3},{2,3},{3,3},{3,63},{63,64},{64,127},{127,128},{128,129}});
    uint64_t normal=0,exhaustive=0,random=0;
    for (int cap=0;cap<=max_hops;++cap) normal+=exercise(fixtures,cap);
    normal+=exercise(Graph(5,{}),0);
    std::vector<std::pair<Node,Node>> choices;
    for (Node u=0;u<4;++u) for (Node v=0;v<4;++v) if (u!=v) choices.emplace_back(u,v);
    for (unsigned mask=0;mask<(1u<<choices.size());++mask) {
        std::vector<std::pair<Node,Node>> edges;
        for (unsigned i=0;i<choices.size();++i) if ((mask>>i)&1) edges.push_back(choices[i]);
        exhaustive+=exercise(Graph(4,edges),6);
    }
    std::mt19937 engine(629381);
    for (unsigned trial=0;trial<40;++trial) {
        const Node n=8+trial%13;
        std::vector<std::pair<Node,Node>> edges;
        for (Node u=0;u<n;++u) for (Node v=0;v<n;++v) if (engine()%100<18) {
            edges.emplace_back(u,v);
            if(engine()%11==0) edges.emplace_back(u,v);
        }
        random+=exercise(Graph(n,edges),trial%7);
    }
    std::cout<<"fixtures="<<normal<<" exhaustive="<<exhaustive<<" random="<<random
             <<" unique_decisions_per_case="<<normal+exhaustive+random
             <<" representations_per_decision=8 (4 layouts times 2 emitters)\n";
}
