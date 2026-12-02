// Byte-level equivalence and all-pair answer checks, including 128-root batch boundaries.
#define WKRI_PRESSURE_LIBRARY
#include "pressure.cpp"
#include <random>

void same(const Index& a,const Index& b) {
    if(a.order!=b.order || a.in_receiver!=b.in_receiver || a.out_receiver!=b.out_receiver)
        throw std::runtime_error("row or order mismatch");
    for(size_t u=0;u<a.out.size();++u) {
        if(a.out_labels[u].bytes!=b.out_labels[u].bytes || a.in_labels[u].bytes!=b.in_labels[u].bytes
           || a.out_labels[u].last!=b.out_labels[u].last || a.in_labels[u].last!=b.in_labels[u].last)
            throw std::runtime_error("label mismatch at vertex "+std::to_string(u));
    }
}

int main() {
    std::mt19937 random(571);
    int graphs=0;uint64_t queries=0;
    for(int n:{1,2,5,17,137,345})for(int p:{0,1,5,17,60}) {
        Adj out(n),in(n);
        for(int u=0;u<n;++u)for(int v=0;v<n;++v)if(int(random()%100)<p){
            out[u].push_back(v);in[v].push_back(u);
        }
        Index global(out,in,"vcrea",1,false),local(out,in,"vcrea",1,false);
        degree_order(global);degree_order(local);global_rows(global);
        global.extend("gwkri",0);local.extend("lwkri",0);
        for(int percent:{0,25,100}) {
            Index accelerated(out,in,"vcrea",1,false);degree_order(accelerated);global_rows(accelerated);
            int stop=accelerated.order.size()*percent/100;
            if(stop)packed_prefix(accelerated,2,stop);
            if(stop<int(accelerated.order.size()))parallel_global_tail(accelerated,stop,2);
            same(accelerated,global);project(accelerated);same(accelerated,local);
        }
        for(int s=0;s<n;++s) {
            std::vector<int> dist(n,-1),queue{s};dist[s]=0;
            for(size_t j=0;j<queue.size();++j)for(int v:out[queue[j]])if(dist[v]<0){
                dist[v]=dist[queue[j]]+1;queue.push_back(v);
            }
            for(int t=0;t<n;++t)for(int k:{0,1,2,3,4,6,343}) {
                bool yes=0<=dist[t] && dist[t]<=k;
                if(global.query(s,t,k)!=yes || local.query(s,t,k)!=yes)throw std::runtime_error("BFS disagrees");
                ++queries;
            }
        }
        ++graphs;
    }
    std::cout<<graphs<<" graphs, "<<queries<<" threshold decisions per method, byte-identical global and local rows\n";
}
