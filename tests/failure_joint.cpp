#include "../src/failure_reachability/joint.hpp"
#include <iostream>
#include <random>

namespace {
using namespace failure_reach;
using Arc=std::pair<Node,Node>;
uint64_t graphs=0,builds=0,checks=0;

// Stable tail ordering matches CSR edge IDs, including distinct parallel arcs.
// Compute distances by edge-list relaxation, independently of both builders.
std::vector<std::vector<int>> oracle(Node n,const std::vector<Arc>& arcs,Node s) {
    std::vector<std::vector<int>> result;
    for (Edge failed=0;failed<=arcs.size();++failed) {
        auto& d=result.emplace_back(n,max_hops+1);
        d[s]=0;
        for (int k=1;k<=max_hops;++k) {
            for (Edge e=0;e<arcs.size();++e) if (e!=failed) {
                auto [u,v]=arcs[e];
                if (d[u]==k-1 && d[v]>k) d[v]=k;
            }
        }
    }
    return result; // Last row: original distances without deletion.
}

enum Case { General, OneHop, TwoHops };

void test(Node n,std::vector<Arc> arcs,Case scenario=General) {
    ++graphs;
    std::stable_sort(arcs.begin(),arcs.end(),[](Arc a,Arc b){return a.first<b.first;});
    const Graph g(n,arcs);
    RankBuilder original(g);
    JointBuilder joint(g);
    for (Node s=0;s<n;++s) {
        auto truth=oracle(n,arcs,s);
        const auto& d=truth.back();
        // Reuse the same object across sources, all four arms and decreasing caps.
        for (int h:{6,0,5,1,4,2,3}) {
            RankBuildStats ref;
            auto old=original.build<true,false,false,true>(s,h,&ref);
            uint64_t exits=0,eligible=0;
            for (Node t=0;t<n;++t) if (d[t]<=h) {
                for (Edge f=0;f<arcs.size();++f) {
                    const int r=truth[f][t];
                    if (r<=d[t] || r>h) continue;
                    ++exits;
                    if (r!=d[t]+1) continue;
                    for (Edge e=0;e<arcs.size();++e) {
                        auto [u,v]=arcs[e];
                        if (e!=f && v==t && d[u]+1==d[t] && truth[f][u]==d[u]+1) {
                            ++eligible;
                            break;
                        }
                    }
                }
            }
            for (bool inplace:{false,true}) for (bool push:{false,true}) {
                ConstructStats stats;
                auto measured=joint.build(s,h,inplace,push,&stats);
                auto timed=joint.build(s,h,inplace,push);
                builds+=2;
                assert(stats.scans==ref.scans && stats.extra<=stats.scans);
                assert(stats.primary+stats.secondary==exits && stats.primary<=eligible);
                if (!push) assert(!stats.extra && !stats.primary);
                if (s==0 && h==6 && push) {
                    if (scenario==OneHop) assert(stats.primary==2 && stats.extra==2);
                    if (scenario==TwoHops) assert(!stats.primary && !stats.extra);
                }
                for (const auto* row:{&measured,&timed}) {
                    assert(row->nodes==n && row->source==s && row->cap==h);
                    assert(row->edge_count==arcs.size() && row->bytes()==old.bytes());
                    for (Node t=0;t<n;++t) {
                        auto* m=row->lookup(t);
                        assert(bool(m)==(d[t]<=h));
                        if (m) assert(m->first==d[t]);
                        int j=0;
                        for (Edge e=0;e<arcs.size();++e) {
                            const int r=truth[e][t];
                            if (m && r>d[t]) {
                                assert(j<m->size && m->edges[j]==e);
                                assert(m->last[j]==std::min(h,r-1));
                                ++j;
                            }
                            for (int k=0;k<=h;++k) {
                                auto [u,v]=arcs[e];
                                assert(row->allows({s,t,k,u,v,e})==(r<=k));
                                ++checks;
                            }
                        }
                        if (m) assert(j==m->size);
                    }
                }
            }
        }
    }
}
}

int main() {
    for (unsigned mask=0;mask<4096;++mask) {
        std::vector<Arc> arcs;
        unsigned bit=0;
        for (Node u=0;u<4;++u) for (Node v=0;v<4;++v)
            if (u!=v && (mask>>bit++&1)) arcs.emplace_back(u,v);
        test(4,arcs);
    }
    // +1 via 2: propagation closes exactly two descendant intervals.
    test(5,{{0,2},{0,1},{2,1},{1,3},{3,4}},OneHop);
    // +2 via 2 and 3: the same shape cannot use the tight shortcut.
    test(6,{{0,1},{0,2},{2,3},{3,1},{1,4},{4,5}},TwoHops);
    // Vertex 5 closes different IDs at layers 3 and 4, then propagates to 6.
    test(7,{{0,1},{0,2},{1,3},{1,2},{3,4},{4,5},{2,5},{5,6}});
    // Equal-depth arc 2->3 must not turn a +2 detour into a +1 proof.
    test(7,{{0,1},{0,5},{5,6},{6,2},{1,2},{1,3},{2,3},{3,4}});
    // Empty first intersections still activate. Cross both bitmap boundaries.
    test(130,{{0,0},{0,63},{0,63},{63,64},{0,1},{1,64},{64,127},{127,128},{128,129},{129,63}});
    std::mt19937 rng(81793);
    for (int i=0;i<160;++i) {
        Node n=1+rng()%10;
        std::vector<Arc> arcs;
        for (int j=rng()%30;j>0;--j) {
            Node u=rng()%n,v=rng()%n;
            arcs.emplace_back(u,v);
        }
        test(n,arcs);
    }
    std::cout<<"graphs="<<graphs<<" builds="<<builds<<" query_checks="<<checks
             <<" arms=4 one_hop_push=2 two_hop_push=0 sparse=130\n";
}
