#include "../src/baselines/failure/fused_repair.hpp"
#include <bit>
#include <iostream>
#include <random>

using namespace failure_reach;

namespace {
Count cases=0,questions=0,entries=0;

std::vector<int> distances(const Graph& g,Node s,Edge excluded) {
    const auto& adj=g.side[1];
    std::vector<int> dist(g.n,INT32_MAX);
    std::vector<Node> frontier{s};
    dist[s]=0;
    for (size_t i=0;i<frontier.size();++i) {
        const Node u=frontier[i];
        for (Edge e=adj.offsets[u];e<adj.offsets[u+1];++e) {
            const Node v=adj.neighbors[e];
            if (e==excluded || dist[v]!=INT32_MAX) continue;
            dist[v]=dist[u]+1;
            frontier.push_back(v);
        }
    }
    return dist;
}

void check(const Graph& g) {
    FusedRepair solver(g);
    RankBuilder direct(g);
    for (Node s=0;s<g.n;++s) {
        const auto before=distances(g,s,UINT32_MAX);
        std::vector<std::vector<int>> after;
        for (Edge e=0;e<g.side[1].neighbors.size();++e) after.push_back(distances(g,s,e));
        for (int h=0;h<=max_hops;++h) {
            ++cases;
            RankBuildStats stat;
            auto row=direct.build<true,false,false,true>(s,h,&stat);
            Count activations=0,scans=0,boundary=0,terminal=0,pairs=0;
            for (Node v=0;v<g.n;++v) {
                const auto* m=row.lookup(v);
                if (bool(m)!=(before[v]<=h)) throw std::logic_error("ball");
                if (!m) continue;
                ++entries;
                unsigned layers=0;
                for (unsigned j=0;j<m->size;++j) {
                    if (m->last[j]+1<h) layers|=1u<<m->last[j];
                }
                Count count=(before[v]<h)+std::popcount(layers);
                activations+=count;
                scans+=count*g.side[1].degree(v);
                Count incoming=Count(m->size)*g.side[0].degree(v);
                boundary+=incoming;
                if (before[v]==h) terminal+=incoming;
                pairs+=m->size;
            }
            if (stat.active!=activations || stat.scans!=scans) throw std::logic_error("activation count");
            for (int level=0;level<=3;++level) {
                fault_baseline::SupportRepairStats stats;
                auto result=solver.build(s,h,level,&stats);
                if (stats.boundary_scans!=boundary-(level<=1 ? 0 : terminal) ||
                    stats.affected_targets!=pairs) throw std::logic_error("affected count");
                if (result.masks!=row.masks || result.prefix!=row.prefix || result.bytes()!=row.bytes())
                    throw std::logic_error("directory");
                for (Node v=0;v<g.n;++v) {
                    const auto* x=result.lookup(v);
                    const auto* y=row.lookup(v);
                    if (bool(x)!=bool(y)) throw std::logic_error("presence");
                    if (x && (x->first!=y->first || x->size!=y->size ||
                        x->edges!=y->edges || x->last!=y->last)) throw std::logic_error("record");
                    for (Edge e=0;e<after.size();++e) {
                        for (int k=0;k<=h;++k) {
                            if (result.allows({s,v,k,0,0,e})!=(after[e][v]<=k))
                                throw std::logic_error("delete and search");
                            if (level==1) ++questions;
                        }
                    }
                }
            }
        }
    }
}
}

int main() {
    for (unsigned mask=0;mask<4096;++mask) {
        std::vector<std::pair<Node,Node>> edges;
        unsigned i=0;
        for (Node u=0;u<4;++u) for (Node v=0;v<4;++v)
            if (u!=v && (mask>>i++&1u)) edges.emplace_back(u,v);
        check(Graph(4,edges));
    }
    check(Graph(68,{{0,0},{0,63},{0,63},{63,64},{64,65},{65,66},{66,67},{67,0},{0,1},{1,64}}));
    std::mt19937 rng(61403);
    for (int i=0;i<100;++i) {
        Node n=2+rng()%14;
        std::vector<std::pair<Node,Node>> edges;
        for (unsigned j=0;j<n*3;++j) edges.emplace_back(rng()%n,rng()%n);
        check(Graph(n,edges));
    }
    std::cout<<"source_horizon_cases="<<cases<<" records="<<entries
             <<" independent_positions="<<questions<<" levels=4\n";
}
