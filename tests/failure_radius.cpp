#include "../src/failure_reachability/radius.hpp"
#include <iostream>
#include <random>

namespace {
using namespace failure_reach;
using Arc=std::pair<Node,Node>;
struct Case { Query q; bool yes; };
struct Policy { size_t bytes; int cap; bool selective; };
constexpr Policy policies[]{{0,0,false},{16,1,true},{32,64,false},{4096,-1,true},{4096,-2,true}};
size_t graphs=0,positions=0,sparse_checks=0,fixed_checks=0,auto_checks=0,growth=0;

void verify(const Graph& g,Node s,int h,const std::vector<Case>& stream,bool audit=false) {
    auto check=[&](const Case& row,bool result,int radius) {
        if (result==row.yes) return;
        std::cerr<<"graph="<<graphs<<" s="<<s<<" t="<<row.q.t<<" fault="<<row.q.failed
                 <<" H="<<h<<" k="<<row.q.k<<" radius="<<radius<<" expected="<<row.yes<<'\n';
        throw std::logic_error("radius deletion query mismatch");
    };
    SparseSearch search(g);
    for (const auto& row:stream) check(row,search.run(row.q),-2);
    sparse_checks+=stream.size();
    for (int radius=-1;radius<=h;++radius) {
        for (const auto& [bytes,cap,selective]:policies) {
            Radius method(g,s,h,bytes,cap,selective,radius);
            int previous=method.prefix().radius;
            Count charged=0;
            for (const auto& row:stream) {
                AdaptiveStats stats;
                const auto budget=method.prefix().probe_budget();
                check(row,method.allows(row.q,audit ? &stats : nullptr),radius);
                if (audit && cap==-2 && stats.scans>budget)
                    throw std::logic_error("trial exceeded its starting budget");
                const auto& p=method.prefix();
                if (audit && radius<0) {
                    charged+=stats.scans;
                    if (stats.fallback) {
                        search.run(row.q);
                        charged+=search.scans;
                    }
                    if (p.paid!=charged) throw std::logic_error("wrong credit after fallback");
                }
                if (p.work>65536 || p.radius<previous || p.radius>h ||
                    (radius<0 ? p.work>p.paid/4 : p.radius!=radius))
                    throw std::logic_error("invalid expansion or work budget");
                if (p.radius>previous) ++growth;
                previous=p.radius;
            }
            (radius<0 ? auto_checks : fixed_checks)+=stream.size();
        }
    }
}

void all_edges(Node n,const std::vector<Arc>& edges,std::mt19937& rng) {
    ++graphs;
    const Graph g(n,edges);
    const auto& out=g.side[1];
    for (Node s=0;s<n;++s) {
        std::array<std::vector<Case>,max_hops+1> streams;
        for (Node u=0;u<n;++u) for (Edge e=out.offsets[u];e<out.offsets[u+1];++e) {
            // The oracle never consults a prefix index, reverse CSR or a query cache.
            std::vector<int> d(n,-1);
            d[s]=0;
            std::vector<Node> queue{s};
            for (size_t i=0;i<queue.size();++i) {
                Node a=queue[i];
                for (Edge j=out.offsets[a];j<out.offsets[a+1];++j) {
                    Node b=out.neighbors[j];
                    if (j!=e && d[b]<0) {
                        d[b]=d[a]+1;
                        queue.push_back(b);
                    }
                }
            }
            for (Node t=0;t<n;++t) for (int h=0;h<=max_hops;++h) for (int k=0;k<=h;++k) {
                streams[h].push_back({{s,t,k,u,out.neighbors[e],e},d[t]>=0 && d[t]<=k});
                ++positions;
            }
        }
        for (int h=0;h<=max_hops;++h) {
            auto& stream=streams[h];
            std::shuffle(stream.begin(),stream.end(),rng);
            verify(g,s,h,stream);
        }
    }
}

// Each target has a two-hop path and a four-hop bypass. Rewire only the
// final edges to make all targets share one damaged prefix, or none.
void arms(bool shared) {
    ++graphs;
    constexpr Node width=12;
    std::vector<Arc> edges;
    for (Node i=0;i<width;++i) {
        const Node a=1+width+i,b=a+width,c=b+width;
        edges.emplace_back(0,a);
        edges.emplace_back(0,b);
        edges.emplace_back(b,c);
        edges.emplace_back(c,a);
        edges.emplace_back(shared ? 1+width : a,1+i);
    }
    const Graph g(1+4*width,edges);
    std::vector<Case> stream;
    for (int pass=0;pass<8;++pass) for (Node i=0;i<width;++i) {
        const Node j=pass%2 ? width-1-i : i;
        const Node arm=shared ? 0 : j;
        for (int k:{3,5,2,4,6}) {
            stream.push_back({{0,1+j,k,0,1+width+arm,2*arm},k>=4});
            stream.push_back({{0,1+j,k,0,1+2*width+arm,2*arm+1},true});
        }
    }
    verify(g,0,max_hops,stream,true);
}

// The only bypass is the first outgoing arc of 2 but the last incoming
// arc of 1. With no cache, the same short question has a changing trial
// budget as the prefix reaches a wide layer and later exhausts it.
void wide_layer() {
    std::vector<Arc> edges{{0,1},{0,2}};
    for (Node u=2043;u<=6140;++u) edges.emplace_back(u,1);
    edges.emplace_back(2,1);
    for (Node v=3;v<=2042;++v) edges.emplace_back(2,v);
    const Graph g(6141,edges);
    const Query q{0,1,2,0,1,0};
    SparseSearch search(g);
    if (!search.run(q) || search.scans!=3) throw std::logic_error("bypass order");
    Radius method(g,0,2,0,-2,true,-1);
    for (unsigned budget:{20,4096,4096,16}) {
        const auto& p=method.prefix();
        const auto prior=p.paid;
        AdaptiveStats stats;
        if (p.probe_budget()!=budget || !method.allows(q,&stats) || !stats.fallback ||
            stats.scans!=budget || stats.abandoned!=budget || p.paid!=prior+budget+search.scans)
            throw std::logic_error("wide-layer trial and fallback accounting");
    }
    Radius endpoint(g,0,2,0,-1,true,1);
    AdaptiveStats stats;
    if (!endpoint.allows(q,&stats) || !stats.fallback || stats.scans!=16)
        throw std::logic_error("endpoint trial comparison");
}

// At the work limit, the entire next layer must fit. A missing target
// outside the retained prefix is unresolved, not necessarily unreachable.
void boundary() {
    for (size_t count:{65534,65535}) {
        std::vector<Arc> edges{{0,1},{0,2}};
        edges.insert(edges.end(),count,{1,3});
        const Graph g(4,edges);
        Radius method(g,0,2,16,1,true,2);
        const auto& p=method.prefix();
        if (p.radius!=(count==65534 ? 2 : 1) || p.work!=(count==65534 ? 65536 : 2))
            throw std::logic_error("incomplete prefix layer");
        if (!method.allows({0,3,2,0,2,1}) || method.allows({0,3,2,0,1,0}))
            throw std::logic_error("missing target after truncation");
    }
}
}

int main() {
    std::mt19937 rng(71933);
    for (int code=0;code<729;++code) {
        int bits=code;
        std::vector<Arc> edges;
        for (Node u=0;u<3;++u) for (Node v=0;v<3;++v) if (u!=v) {
            for (int k=0;k<bits%3;++k) edges.emplace_back(u,v);
            bits/=3;
        }
        all_edges(3,edges,rng);
    }
    for (int i=0;i<32;++i) {
        Node n=3+rng()%8;
        std::vector<Arc> edges{{0,1},{0,1},{1,0},{1,1}};
        for (Node j=0;j<2*n;++j) edges.emplace_back(rng()%n,rng()%n);
        std::shuffle(edges.begin(),edges.end(),rng);
        all_edges(n,edges,rng);
    }
    arms(true);
    arms(false);
    boundary();
    wide_layer();
    if (!growth) throw std::logic_error("dynamic expansion never exercised");
    std::cout<<"graphs="<<graphs<<" oracle_positions="<<positions<<" sparse="<<sparse_checks
             <<" expansions="<<growth<<" fixed="<<fixed_checks<<" automatic="<<auto_checks<<'\n';
}
