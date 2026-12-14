#include "../src/failure_reachability/demand.hpp"
#include "../src/failure_reachability/change_snapshots.hpp"
#include <random>
#include <iostream>

using namespace failure_reach;
int main(){
    std::mt19937 rng(61403);
    size_t checks=0;
    for(int mask=1;mask<4196;++mask){
        Node n=mask<4096?4:10;
        std::vector<std::pair<Node,Node>> edges;
        int bits=mask;
        for(Node u=0;u<n;++u)for(Node v=0;v<n;++v){
            if(n==4 && u==v)continue;
            int copies=n==4?bits%2:(rng()%4?0:1+rng()%2);
            bits/=2;
            while(copies-->0)edges.emplace_back(u,v);
        }
        Graph g(n,edges);
        for(Node s=0;s<n;++s)for(int h=0;h<=6;++h){
            Snapshots snapshots(g,s,h);
            auto row=snapshots.encode(g,s,h);
            Demand tiny(g,s,h,1),adaptive(g,s,h,64),endpoint(g,s,h,64,false),plain(g,s,h,0);
            FirstArrival dag(g,s,h);
            for(Edge e=0;e<edges.size();++e){
                auto [u,v]=edges[e];
                std::vector<int> d(n,99);
                d[s]=0;
                for(int i=0;i<h;++i)for(Edge j=0;j<edges.size();++j){
                    auto [a,b]=edges[j];
                    if(j!=e && d[a]==i)d[b]=std::min(d[b],i+1);
                }
                for(Node t=0;t<n;++t)for(int i=0;i<=h;++i){
                    int k=i%2?h-i/2:i/2;
                    Query q{s,t,k,u,v,e};
                    bool y=d[t]<=k;
                    int z=dag.decide(t,e,k);
                    assert(z<0 || z==y);
                    assert(snapshots.allows(q)==y && row.allows(q)==y && tiny.allows(q)==y);
                    assert(adaptive.allows(q)==y && endpoint.allows(q)==y && plain.allows(q)==y);
                    ++checks;
                }
            }
        }
    }
    std::cout<<checks<<" checks\n";
}
