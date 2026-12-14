#include "layer_flow.hpp"
#include "layer_policy.hpp"
#include "layer_race.hpp"
#include "change_snapshots.hpp"
#include "online_fault_cache.hpp"
#include "../baselines/failure/fused_repair.hpp"
#include "../baselines/failure/subtree.hpp"

struct Spec {
    std::string name;
    int h=0,mode=-1,lambda=4,cap=1024,block=0,delay=0;
    bool immediate=false;
    size_t cache=0;
    explicit Spec(std::string id):name(id){
        if(id[0]=='f' && id!="front" && id!="fused"){
            h=id[1]-'0';
            cap=id[2]=='b'?1024:-2;
            cache=id[3]=='1'?1024:0;
            if(id.size()>4)delay=id[4]=='l'?1:16;
        } else if(id.starts_with("p") || id.starts_with("r")){
            // p{mode}{multiplier}{start}[i], r...-block, r9 fixed
            mode=id[1]=='9'?-1:id[1]-'0';
            lambda=id[2]-'0';
            h=id[3]-'0';
            immediate=id.ends_with('i');
            if(id[0]=='r')block=std::stoi(id.substr(5));
            if(id.ends_with('z'))cap=0;
        }
    }
};

bool terminal(const Query& q,const Graph& g){
    return q.s==q.t || !q.k || g.side[1].degree(q.s)==unsigned(q.s==q.u) ||
           g.side[0].degree(q.t)==unsigned(q.t==q.v);
}

struct Result {
    Count build=0,first=0,replay=0,bytes=0,work=0,p95=0,worst=0;
    int depth=-1;
};

template<bool Observe>
void trial(const Graph& g,const Stream& a,const Spec& c,int r,size_t n){
    std::vector<uint8_t> ans(n);
    std::vector<Time> times(Observe?n:0);
    auto s=a.q[0].s;
    Result z;
    auto& m=c.name;
    auto start=Clock::now();
    auto bench=[&](auto query,auto finish){
        z.build=elapsed(start);
        auto invoke=[&](const Query& q){
            return terminal(q,g)?q.s==q.t:bool(query(q));
        };
        auto t=Clock::now();
        for(size_t i=0;i<n;++i){
            if constexpr(Observe){
                auto a0=Clock::now();
                ans[i]=invoke(a.q[i]);
                times[i]=elapsed(a0);
            }else ans[i]=invoke(a.q[i]);
        }
        z.first=elapsed(t);
        if(!std::equal(ans.begin(),ans.end(),a.truth.begin()))std::abort();
        finish();
        if constexpr(Observe){
            std::sort(times.begin(),times.end());
            z.p95=times[(95*n-1)/100];
            z.worst=times.back();
        }else{
            t=Clock::now();
            for(size_t i=0;i<n;++i)ans[i]=invoke(a.q[i]);
            z.replay=elapsed(t);
            if(!std::equal(ans.begin(),ans.end(),a.truth.begin()))std::abort();
        }
    };
    auto simple=[&](auto&& row){
        bench([&](const Query& q){return row.allows(q);},[&]{z.bytes=row.bytes();});
    };
    if(m=="direct" || m=="fused"){
        RankRow row=m=="direct"?RankBuilder(g).build(s,6):FusedRepair(g).build(s,6,3);
        bench([&](const Query& q){return row.allows(q);},[&]{z.bytes=sizeof(row)+row.bytes();});
    }else if(m=="snapshot")simple(Snapshots(g,s,6));
    else if(m=="subtree")simple(fault_baseline::SubtreeSSRP(g,s,6).build());
    else if(m=="bfs")simple(ReverseBFS(g,s,6));
    else if(m=="dag"){
        FirstArrival idx(g,s,6);
        Search bi(g);
        bench([&](const Query& q){int x=idx.decide(q.t,q.failed,q.k);return x<0?bi.run(q,true):bool(x);},
              [&]{z.bytes=idx.bytes()+bi.bytes();});
    }else if(m=="witness"){
        Tree u(g,s,6),v(g,s,6,true);
        Search bi(g);
        bench([&](const Query& q){return u.distance[q.t]>=0 && u.distance[q.t]<=q.k &&
            (u.witness_survives(q.t,q.failed)||v.witness_survives(q.t,q.failed)||bi.run(q,true));},
            [&]{z.bytes=bi.bytes();for(auto x:{&u,&v})z.bytes+=sizeof(Tree)+4*(x->distance.capacity()+
                x->parent.capacity()+x->link.capacity()+x->queue.capacity())+x->alternate.capacity();});
    }else if(m=="bi"){
        Search bi(g);
        bench([&](const Query& q){return bi.run(q,true);},[&]{z.bytes=bi.bytes();});
    }else if(m=="sparse"){
        SparseSearch bi(g);
        bench([&](const Query& q){return bi.run(q);},[&]{z.bytes=bi.bytes();});
    }else if(m=="front" || m=="bare"){
        Radius idx(g,s,6,0,m=="front"?-2:1024,true,-1);
        bench([&](const Query& q){return idx.allows(q);},[&]{
            z.bytes=idx.bytes();z.work=idx.prefix().work;z.depth=idx.prefix().radius;
        });
    }else if(m=="lru"){
        OnlineLru lru;
        bench([&](const Query& q){return lru.allows(g,q);},[&]{z.bytes=lru.bytes();});
    }else if(m=="ball"){
        FaultBall b;
        bench([&](const Query& q){
            if(b.key!=fault_key(q))b.fill(g,q);
            return b.depth[q.t]<=q.k;
        },[&]{z.bytes=b.bytes()+sizeof(b);});
    }else if(m[0]=='f'){
        std::optional<Radius> row;
        std::optional<SparseSearch> bi;
        auto build=[&]{row.emplace(g,s,6,c.cache,c.cap,true,c.h);};
        if(!c.delay)build();
        bench([&](const Query& q){
            if(!row){
                if(c.delay==16 && (&q-a.q.data())<16){
                    if(!bi)bi.emplace(g);
                    return bi->run(q);
                }
                build();
            }
            return row->allows(q);
        },[&]{
            z.bytes=sizeof(row)+sizeof(bi);
            if(bi)z.bytes+=bi->bytes()-sizeof(*bi);
            if(row){
                z.bytes+=row->bytes()-sizeof(*row);
                z.depth=row->prefix().radius;z.work=row->prefix().work;
            }
        });
    }else if(m[0]=='r'){
        LayerPrefix idx(g,s,c.h);
        LayerRace race(g);
        Count balance=0;
        bench([&](const Query& q){
            if(c.mode>=0 && idx.can_grow() && balance>=c.lambda*idx.next_cost()){
                int a=idx.decide(q.t,q.failed,q.k);
                if(a>=0)return bool(a);
                idx.extend();
                balance=0;
            }
            RaceTrace tr{};
            bool ans=race.allows(q,idx,c.block,c.mode>=0?&tr:nullptr,true,idx.radius());
            if(c.mode>=0)balance+=c.mode==3?tr.credit_boundary:tr.credit_tight;
            return ans;
        },[&]{z.bytes=idx.bytes()+race.bytes()+sizeof(balance);z.depth=idx.radius();z.work=idx.work();});
    }else if(m[0]=='p'){
        Layer row(g,s,c.h,c.mode,c.lambda,c.cap,c.immediate);
        bench([&](const Query& q){return row.allows(q);},
              [&]{z.bytes=row.bytes();z.depth=row.radius();z.work=row.work();});
    }else std::abort();
    rusage ru{};getrusage(RUSAGE_SELF,&ru);
    std::cout<<m<<'\t'<<r<<'\t'<<n<<'\t'<<z.build<<'\t'<<z.first<<'\t'<<z.replay<<'\t'
             <<z.bytes<<'\t'<<z.depth<<'\t'<<z.work<<'\t'<<z.p95<<'\t'<<z.worst<<'\t'<<ru.ru_maxrss<<std::endl;
}

int main(int argc,char** argv){
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    Node s=std::stoul(argv[3]);
    Stream flow(g,s,argv[4]);
    bool stress=std::string(argv[5])=="wiki";
    bool horizon=std::string(argv[5])=="sample";
    std::vector<Spec> arms;
    for(int i=6;i<argc;i++)arms.emplace_back(argv[i]);
    std::vector<size_t> lens;
    for(size_t n:{4,16,64,256})if(horizon && n<flow.q.size())lens.push_back(n);
    lens.push_back(flow.q.size());
    for(size_t n:lens)for(int r=0;r<(stress?7:5);++r)for(size_t j=0;j<arms.size();++j){
        const auto& m=arms[(s+n+j+r*((arms.size()+4)/5))%arms.size()];
        pid_t pid=fork();
        if(!pid){
            if(stress)trial<true>(g,flow,m,r,n);
            else trial<false>(g,flow,m,r,n);
            _exit(0);
        }
        int status;
        if(pid<0 || waitpid(pid,&status,0)!=pid || status)return 1;
    }
}
