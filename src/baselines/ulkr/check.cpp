#include "ulkr.hpp"
#include <iostream>
int main() {
    for(unsigned mask=0;mask<(1u<<12);++mask) {
        std::vector<std::pair<khop::Node,khop::Node>> edges;
        unsigned bit=0;
        int dist[4][4];
        for(unsigned s=0;s<4;++s) for(unsigned t=0;t<4;++t) {
            dist[s][t]=s==t?0:1000;
            if(s!=t && (mask&(1u<<bit++))) {edges.emplace_back(s,t); dist[s][t]=1;}
        }
        for(int m=0;m<4;++m) for(int s=0;s<4;++s) for(int t=0;t<4;++t)
            dist[s][t]=std::min(dist[s][t],dist[s][m]+dist[m][t]);
        khop::Graph g(4,edges);
        ulkr::Solver solver(g,ulkr::degree_order(g));
        for(unsigned s=0;s<4;++s) for(unsigned t=0;t<4;++t) for(int k=0;k<5;++k) {
            bool exact=dist[s][t]<=k;
            if(solver.query({s,t,k,-1})!=exact || solver.lower.within(s,t,k)!=exact ||
               (solver.upper.within(s,t,k) && !exact)) throw std::logic_error("oracle disagreement");
        }
    }
    std::cout<<"4096 directed graphs, 327680 threshold decisions passed\n";
}
