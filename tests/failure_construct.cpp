#include "../src/failure_reachability/construct.hpp"
#include <iostream>
#include <random>

using namespace failure_reach;
using Arc=std::pair<Node,Node>;
uint64_t graphs=0, checks=0, builds=0;
void check(bool b) { if(!b) throw std::logic_error("construction mismatch"); }

void test(Node n,std::vector<Arc> arcs) {
    ++graphs;
    std::stable_sort(arcs.begin(),arcs.end(),[](Arc a,Arc b){return a.first<b.first;});
    Graph g(n,arcs);
    std::vector<Node> roots;
    for(Node i=0;i<std::min(n,8u);++i) roots.push_back(i);
    // Edge-list relaxation stays independent of the CSR builders.
    std::vector<std::vector<int>> truth;
    for (auto s:roots) for (Edge f=0;f<=arcs.size();++f) {
        auto& d=truth.emplace_back(n,7);
        d[s]=0;
        for(int h=1;h<=6;++h) for(Edge e=0;e<arcs.size();++e) if(e!=f) {
            auto [u,v]=arcs[e];
            if(d[u]==h-1 && d[v]>h) d[v]=h;
        }
    }
    for(int h=0;h<=6;++h) {
        uint64_t ref=0,visits=0;
        for(int m=0;m<9;++m) {
            ConstructStats stats;
            auto rows=construct(g,roots,h,m,&stats);
            ++builds;
            check(rows.size()==roots.size());
            if(!m) {ref=canonical(rows);visits=stats.scans;}
            else check(ref==canonical(rows));
            if(m==2 || m==3) check(stats.scans==visits);
            if(m>=7) check(stats.extra==visits && stats.scans<=visits);
            for(size_t i=0;i<roots.size();++i) for(Node t=0;t<n;++t) {
                auto& row=rows[i];
                auto first=truth[i*(arcs.size()+1)+arcs.size()][t];
                auto p=row.lookup(t);
                check((first<=h)==bool(p) && (!p || first==p->first));
                for(Edge e=0;e<arcs.size();++e) for(int k=0;k<=h;++k) {
                    bool answer=row.allows({roots[i],t,k,arcs[e].first,arcs[e].second,e});
                    check(answer==(truth[i*(arcs.size()+1)+e][t]<=k));
                    ++checks;
                }
            }
        }
    }
}

int main() {
    for(unsigned mask=0;mask<4096;++mask) {
        unsigned bit=0;
        std::vector<Arc> arcs;
        for(Node u=0;u<4;++u) for(Node v=0;v<4;++v) if(u!=v && (mask>>bit++&1)) arcs.emplace_back(u,v);
        test(4,arcs);
    }
    test(7,{{0,1},{1,2},{1,3},{3,2},{0,4},{4,5},{5,1},{2,6}});
    test(8,{{0,0},{0,1},{0,1},{1,2},{2,3},{3,4},{4,5},{5,6},{6,7},{7,1},{4,4}});
    std::mt19937 rng(61443);
    for(int i=0;i<100;++i) {
        Node n=1+rng()%10;
        std::vector<Arc> arcs;
        for(int j=rng()%30;j>0;--j) arcs.emplace_back(rng()%n,rng()%n);
        test(n,arcs);
    }
    std::cout<<"graphs="<<graphs<<" builds="<<builds<<" query_checks="<<checks<<std::endl;
}
