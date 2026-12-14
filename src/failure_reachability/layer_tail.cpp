#include "layer_flow.hpp"
#include "layer_policy.hpp"
#include "layer_race.hpp"
#include "forward_truth.hpp"

struct Method {
    int h;
    std::string name;
    int cap=0;
    unsigned block=0;
    bool reverse=true;
};
struct Row {
    Time ns=0;
    Count scans=0,probes=0,bi=0,growth=0;
};

template<bool Audit>
void trial(const Graph& g,const Stream& input,const Method& m,int round) {
    const Node s=input.q[0].s;
    std::vector<Row> rows(input.q.size());
    std::vector<uint8_t> answers(rows.size());
    Time build=0;
    size_t bytes=0;
    auto start=Clock::now();
    auto run=[&](auto query,auto capacity) {
        build=elapsed(start);
        size_t prev=capacity();
        for(size_t i=0;i<rows.size();++i) {
            const auto& q=input.q[i];
            auto& x=rows[i];
            const auto before=Clock::now();
            if(q.s==q.t || q.k==0 || g.side[1].degree(q.s)==unsigned(q.s==q.u) ||
               g.side[0].degree(q.t)==unsigned(q.t==q.v))answers[i]=q.s==q.t;
            else answers[i]=query(q,x);
            if constexpr(Audit) {
                const size_t after=capacity();
                x.growth=after-prev;
                prev=after;
            } else x.ns=elapsed(before);
        }
        bytes=capacity();
    };
    if(m.h<0) {
        FirstArrival index(g,s,6);
        Search search(g);
        run([&](const Query& q,Row& x){
            int a=index.decide(q.t,q.failed,q.k);
            if(a>=0)return bool(a);
            if constexpr(Audit)x.bi=1;
            return search.run(q,true);
        },[&]{return index.bytes()+search.bytes();});
    } else if(m.block) {
        LayerPrefix prefix(g,s,m.h);
        LayerRace race(g);
        run([&](const Query& q,Row& x){
            RaceTrace tr;
            bool result=race.allows(q,prefix,m.block,Audit?&tr:nullptr,m.reverse,m.h);
            if constexpr(Audit){x.scans=tr.scans;x.probes=tr.probes;x.bi=tr.fallback;}
            return result;
        },[&]{return prefix.bytes()+race.bytes();});
    } else {
        Layer fixed(g,s,m.h,-1,1,m.cap);
        run([&](const Query& q,Row& x){
            LayerTrace tr;
            bool result=fixed.allows(q,Audit?&tr:nullptr);
            if constexpr(Audit){x.scans=tr.scans;x.probes=tr.probes;x.bi=tr.fallback;}
            return result;
        },[&]{return fixed.bytes();});
    }
    if(answers!=input.truth)throw std::logic_error("wrong answer");
    std::cout<<s<<' '<<m.h<<' '<<m.name<<' '<<round<<' '<<build<<' '<<bytes;
    for(const auto& x:rows) {
        if constexpr(Audit)std::cout<<' '<<x.scans<<','<<x.probes<<','<<x.bi<<','<<x.growth;
        else std::cout<<' '<<x.ns;
    }
    std::cout<<std::endl;
}

int main(int argc,char** argv) {
    if(argc!=5)return 1;
    Graph g=Graph::load(std::stoul(argv[1]),argv[2]);
    Node s=std::stoul(argv[3]);
    Stream input(g,s,argv[4]);
    if(input.truth!=forward_truth(g,input.q))throw std::logic_error("truth mismatch");
    std::vector<Method> methods{{-1,"dag"}};
    LayerPrefix candidate(g,s,0);
    for(;;) {
        int h=candidate.radius();
        for(auto [name,cap]:{std::pair{"exact",0},{"restart",1024},{"front",-2}})
            methods.push_back({h,name,cap});
        for(unsigned b:{16u,64u})for(bool rev:{true,false})
            methods.push_back({h,(rev?"rev":"bi")+std::to_string(b),0,b,rev});
        if(!candidate.can_grow())break;
        candidate.extend();
    }
    // Rotate the complete list. Collect per-edge diagnostics in a separate child.
    for(int r=0;r<=7;++r)for(size_t j=0;j<methods.size();++j) {
        const Method& m=methods[(j+s+r*(methods.size()/7+1))%methods.size()];
        pid_t pid=fork();
        if(pid==0) {
            if(r==7)trial<true>(g,input,m,-1);
            else trial<false>(g,input,m,r);
            _exit(0);
        }
        int status;
        if(pid<0 || waitpid(pid,&status,0)!=pid || status)return 1;
    }
}
