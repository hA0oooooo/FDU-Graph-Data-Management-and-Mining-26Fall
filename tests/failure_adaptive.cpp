#include "../src/failure_reachability/adaptive.hpp"
#include <iostream>
#include <random>

namespace {
using namespace failure_reach;
using Arc=std::pair<Node,Node>;
struct Policy { size_t bytes; int cap; bool selective; };
constexpr Policy modes[]{
    {0,0,true},{0,-1,true},{1,1,false},{12,64,true},
    {16,3,false},{32,1,true},{256,-1,false},{4096,-1,true}
};
size_t graphs=0,positions=0,requests=0;

// Edge IDs follow stable grouping by tail, independently of reverse CSR order.
void check(Node n,std::vector<Arc> edges,bool replay) {
    ++graphs;
    const Graph graph(n,edges);
    std::stable_sort(edges.begin(),edges.end(),[](Arc a,Arc b){return a.first<b.first;});
    for (Node s=0;s<n;++s) {
        std::vector<int> truth(edges.size()*n,max_hops+1);
        for (Edge e=0;e<edges.size();++e) {
            int* distance=truth.data()+size_t(e)*n;
            distance[s]=0;
            for (int i=0;i<max_hops;++i) {
                for (Edge j=0;j<edges.size();++j) {
                    const auto [u,v]=edges[j];
                    if (e!=j && distance[u]==i && distance[v]>i+1) distance[v]=i+1;
                }
            }
        }
        for (int h=0;h<=max_hops;++h) {
            std::vector<Query> stream;
            for (Edge e=0;e<edges.size();++e) {
                auto [u,v]=edges[e];
                for (Node t=0;t<n;++t) {
                    for (int i=0;i<=h;++i) {
                        // Probe both sides of the threshold before narrowing.
                        int k=i%2 ? h-i/2 : i/2;
                        stream.push_back({s,t,k,u,v,e});
                    }
                }
            }
            positions+=stream.size();
            if (replay) {
                // Interleave colliding keys, then revisit all queries on the same cache.
                std::mt19937 rng(61403+31*s+h);
                std::shuffle(stream.begin(),stream.end(),rng);
                auto end=stream.size();
                stream.reserve(2*end);
                while (end) stream.push_back(stream[--end]);
            }
            requests+=stream.size();
            auto verify=[&](auto& solver,Policy mode) {
                for (const Query& q:stream) {
                    const int d=truth[size_t(q.failed)*n+q.t];
                    if (solver.allows(q)!=(d<=q.k)) {
                        std::cerr<<"graph="<<graphs<<" s="<<s<<" t="<<q.t<<" failed="<<q.failed
                                 <<" H="<<h<<" k="<<q.k<<" distance="<<d<<" bytes="<<mode.bytes
                                 <<" cap="<<mode.cap<<" selective="<<mode.selective<<'\n';
                        throw std::logic_error("single-edge deletion mismatch");
                    }
                }
            };
            ReverseBFS reverse(graph,s,h);
            verify(reverse,{0,-2,false});
            for (Policy mode:modes) {
                Adaptive solver(graph,s,h,mode.bytes,mode.cap,mode.selective);
                verify(solver,mode);
            }
        }
    }
}

// The only surviving entrance comes last. A partial negative scan must never
// become a cached proof, including when later queries hit a shared suffix.
void high_fan_in() {
    std::vector<Arc> edges{{0,1},{0,2},{2,3},{1,4},{4,5},{4,1}};
    for (Node u=6;u<1030;++u) edges.emplace_back(u,1);
    edges.emplace_back(3,1);
    const Graph g(1030,edges);
    const std::array<int,6> distance{0,3,1,2,4,5};
    auto probe=[&](auto& solver) {
        for (int k:{2,6,4,3,1,5,0,6,2,5}) {
            for (Node t:{5u,1u,4u,2u,3u,0u})
                if (solver.allows({0,t,k,0,1,0})!=(distance[t]<=k))
                    throw std::logic_error("abandoned scan poisoned a bound");
        }
    };
    ReverseBFS reverse(g,0,6);
    probe(reverse);
    std::mt19937 rng(23041);
    for (int i=0;i<64;++i) {
        int cap=i<6 ? 1023+i : int(rng()%1032)-1;
        Adaptive solver(g,0,6,i%2 ? 16 : 4096,cap,i%3==0);
        AdaptiveStats stats;
        if (!solver.allows({0,1,3,0,1,0},&stats) || stats.scans>Count(cap<0 ? 1024 : cap)
            || stats.abandoned>stats.scans || stats.fallback>1)
            throw std::logic_error("invalid trial budget");
        probe(solver);
        solver.reset();
        probe(solver);
    }

    // With one slot, a shared predecessor may be displaced by its own
    // consumer. Both policies must preserve the answer at both thresholds.
    for (bool selective:{false,true}) {
        Adaptive solver(g,0,6,16,4096,selective);
        AdaptiveStats stats;
        auto ask=[&](Node t,int k){
            if (solver.allows({0,t,k,0,1,0},&stats)!=(distance[t]<=k))
                throw std::logic_error("collision or invalid bound");
        };
        ask(1,3);
        ask(4,4);
        ask(1,2);
        ask(1,5);
        ask(4,3);
        if (!stats.hits || !stats.writes || (selective && !stats.rejected))
            throw std::logic_error("collision not exercised");
        solver.reset();
        stats={};
        ask(1,3);
        if (stats.hits || !stats.scans) throw std::logic_error("reset retained a certificate");
    }
}
}

int main() {
    for (unsigned mask=0;mask<4096;++mask) {
        std::vector<Arc> edges;
        unsigned i=0;
        for (Node u=0;u<4;++u) for (Node v=0;v<4;++v)
            if (u!=v && (mask>>i++&1u)) edges.emplace_back(u,v);
        check(4,edges,false);
    }
    // Deleting 0->1 changes d(0,1) from 1 to 4. Targets 1,5,6 share
    // parts of that detour; deleting 1->5 or 5->6 breaks its suffix.
    check(9,{{5,6},{0,1},{2,3},{1,5},{0,2},{3,4},{4,1},{5,1},
             {6,6},{0,2},{1,0},{6,7},{7,1},{7,7}},true);
    std::mt19937 rng(61951);
    for (int i=0;i<64;++i) {
        Node n=2+rng()%11;
        std::vector<Arc> edges{{0,1},{0,1},{1,0},{1,1}};
        for (Node j=0;j<2*n;++j) edges.emplace_back(rng()%n,rng()%n);
        std::shuffle(edges.begin(),edges.end(),rng);
        check(n,edges,true);
    }
    high_fan_in();
    std::cout<<"graphs="<<graphs<<" positions="<<positions<<" requests_per_method="<<requests
             <<" adaptive_modes="<<std::size(modes)<<" reverse_modes=1 fan_in_adaptive_modes=64\n";
}
