#include "change_snapshots.hpp"
#include "demand.hpp"
#include "online_fault_cache.hpp"
#include "../baselines/failure/subtree.hpp"
#include <iostream>
#include <random>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>
using namespace failure_reach;
using Clock=std::chrono::steady_clock;

struct Request { Query q; int r; };
using Flow=std::vector<Request>;
struct Panel { Flow sample,warm,pairs; };

// Independent reverse deletion BFS. An original distance is a lower bound
// on any surviving prefix. Edges in a parallel family are interchangeable.
int deleted(const Graph& g,const Tree& tree,const Query& q,std::vector<Node>& mark,Node stamp){
    const auto& in=g.side[0];
    std::vector<Node> queue{q.t};
    mark[q.t]=stamp;
    size_t i=0;
    for(int j=1;j<=6 && i<queue.size();++j){
        size_t end=queue.size();
        for(;i<end;++i){
            Node v=queue[i];
            bool skip=v==q.v;
            for(Edge e=in.offsets[v];e<in.offsets[v+1];++e){
                Node u=in.neighbors[e];
                if(skip && u==q.u){skip=false;continue;}
                if(u==q.s)return j;
                if(mark[u]==stamp || tree.distance[u]<0 || tree.distance[u]+j>6)continue;
                mark[u]=stamp;
                queue.push_back(u);
            }
        }
    }
    return 7;
}

Panel panel(const Graph& g,Node s){
    Panel p;
    Tree tree(g,s,6);
    std::mt19937 rng(61403u+s);
    std::shuffle(tree.queue.begin()+1,tree.queue.end(),rng);
    std::vector<Node> seen(g.n);
    int used[4]={};
    const auto& in=g.side[0];
    const auto& out=g.side[1];
    for(size_t i=1;i<=256 && i<tree.queue.size();++i){
        Node t=tree.queue[i],v=t,u=s;
        int d=tree.distance[t];
        int step=std::uniform_int_distribution<int>(1,d)(rng);
        while(true){
            int count=0;
            for(Edge j=in.offsets[v];j<in.offsets[v+1];++j){
                auto x=in.neighbors[j];
                if(tree.distance[x]+1==tree.distance[v] &&
                    std::uniform_int_distribution<int>(1,++count)(rng)==1)u=x;
            }
            if(tree.distance[v]==step)break;
            v=u;
        }
        Edge e=out.offsets[u];
        while(out.neighbors[e]!=v)++e;
        Query q{s,t,std::uniform_int_distribution<int>(0,6)(rng),u,v,e};
        int r=deleted(g,tree,q,seen,i);
        int cls=r==d?0:r==7?3:r==d+1?1:2;
        bool warm=i%5==0,keep=!warm && used[cls]++<32;
        std::cout<<"C\t"<<s<<'\t'<<t<<'\t'<<q.k<<'\t'<<u<<'\t'<<v<<'\t'<<e<<'\t'<<d<<'\t'<<r
                 <<'\t'<<warm<<'\t'<<keep<<'\n';
        if(warm){p.warm.push_back({q,r});continue;}
        p.sample.push_back({q,r});
        if(!keep)continue;
        int threshold=r<=6?r:d;
        for(int k:{threshold-1,threshold}){
            q.k=k;
            p.pairs.push_back({q,r});
        }
        if(r>6 && d<6){q.k=6;p.pairs.push_back({q,r});}
    }
    std::shuffle(p.pairs.begin(),p.pairs.end(),rng);
    std::cout.flush();
    return p;
}

template<class F>void isolated(F f){
    auto pid=fork();
    if(!pid){f();std::cout.flush();_exit(0);}
    int status;
    if(pid<0 || waitpid(pid,&status,0)!=pid || status)throw std::runtime_error("measurement failed");
}
int64_t elapsed(Clock::time_point start){
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}
auto peak(){
    rusage r{};
    getrusage(RUSAGE_SELF,&r);
    return r.ru_maxrss;
}
size_t bytes(const Tree& x){
    return sizeof(x)+4*(x.distance.capacity()+x.parent.capacity()+x.link.capacity()+x.queue.capacity())+x.alternate.capacity();
}

void measure(const Graph& g,Node s,const Panel& p,int method,int round){
    const char* names[]={"direct","snapshot","subtree","dag-bi","reverse","endpoint","adaptive","witness","bi","lru"};
    auto start=Clock::now();
    DemandStats stats;
    auto bench=[&](auto answer,auto memory){
        auto build=elapsed(start);
        auto rss=peak();
        for(int style=0;style<3;++style){
            if(method==9 && style!=0)break;
            if(style==2 && p.warm.empty())continue;
            isolated([&]{
                const auto& flow=style?p.pairs:p.sample;
                size_t n=method==9?std::min<size_t>(12,flow.size()):flow.size();
                if(style==2)for(auto& a:p.warm)if(answer(a.q)!=(a.r<=a.q.k))std::abort();
                std::vector<uint8_t> result(n);
                for(int pass=0;pass<2;++pass){
                    stats={};
                    auto begin=Clock::now();
                    size_t i=0;
                    for(size_t limit:{12ul,100ul,500ul,n}){
                        if(i==n || limit>n)continue;
                        for(;i<limit;++i)result[i]=answer(flow[i].q);
                        auto ns=elapsed(begin);
                        std::cout<<"T\t"<<s<<'\t'<<round<<'\t'<<names[method]<<'\t'<<style<<'\t'<<pass<<'\t'
                                 <<i<<'\t'<<build<<'\t'<<ns<<'\t'<<memory()<<'\t'<<std::max(rss,peak())<<'\t'
                                 <<stats.roots<<'\t'<<stats.expanded<<'\t'<<stats.scans<<'\t'<<stats.hits<<'\t'
                                 <<stats.shared<<'\n';
                        begin=Clock::now()-std::chrono::nanoseconds(ns);
                    }
                    for(size_t j=0;j<n;++j)if(result[j]!=(flow[j].r<=flow[j].q.k))std::abort();
                }
            });
        }
    };
    if(method==0){
        auto row=RankBuilder(g).build(s,6);
        bench([&](auto q){return row.allows(q);},[&]{return row.bytes()+sizeof(row);});
    } else if(method==1){
        Snapshots row(g,s,6);
        bench([&](auto q){return row.allows(q);},[&]{return row.bytes();});
    } else if(method==2){
        auto row=fault_baseline::SubtreeSSRP(g,s,6).build();
        bench([&](auto q){return row.allows(q);},[&]{return row.bytes()+sizeof(row);});
    } else if(method==3){
        FirstArrival dag(g,s,6);
        Search search(g);
        bench([&](const Query& q){
            int a=dag.decide(q.t,q.failed,q.k);
            return a<0?search.run(q,true):bool(a);
        },[&]{return dag.bytes()+search.bytes();});
    } else if(method<=6){
        Demand row(g,s,6,method==4?0:4096,method==6);
        bench([&](const Query& q){return row.allows(q,round<0?&stats:nullptr);},[&]{return row.bytes();});
    } else if(method==7){
        Tree a(g,s,6),b(g,s,6,true);
        Search search(g);
        bench([&](const Query& q){
            return a.distance[q.t]>=0 && a.distance[q.t]<=q.k &&
                   (a.witness_survives(q.t,q.failed) || b.witness_survives(q.t,q.failed) || search.run(q,true));
        },[&]{return bytes(a)+bytes(b)+search.bytes();});
    } else if(method==8){
        Search search(g);
        bench([&](const Query& q){return search.run(q,true);},[&]{return search.bytes();});
    } else {
        OnlineLru lru;
        bench([&](const Query& q){return lru.allows(g,q);},[&]{return lru.bytes();});
    }
}

int main(int argc,char** argv){
    auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    for(int arg=3;arg<argc;++arg){
        Node s=std::stoul(argv[arg]);
        Panel p=panel(graph,s);
        if(p.sample.empty())throw std::runtime_error("empty ball");
        for(int m:{4,5,6})isolated([&]{measure(graph,s,p,m,-1);});
        for(int r=0;r<5;++r)for(int i=0;i<10;++i)
            isolated([&]{measure(graph,s,p,(i+r+s)%10,r);});
    }
}
