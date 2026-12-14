#include "radius.hpp"
#include "rank.hpp"
#include <chrono>
#include <iostream>
#include <sstream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

using namespace failure_reach;
using Clock=std::chrono::steady_clock;
using Time=int64_t;
Time elapsed(Clock::time_point start){
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

struct Stream {
    std::vector<Query> q;
    std::vector<uint8_t> truth;
    Stream(const Graph& g,Node source,const std::string& path){
        std::ifstream f(path);
        std::string header;
        std::getline(f,header);
        Query x;
        int d,r;
        const auto& out=g.side[1];
        while(f>>x.s>>x.t>>x.k>>x.failed>>x.u>>x.v>>d>>r){
            if(x.s!=source || x.t>=g.n || x.k<0 || x.k>6 || r<d || x.u>=g.n ||
               x.failed<out.offsets[x.u] || x.failed>=out.offsets[x.u+1] ||
               out.neighbors[x.failed]!=x.v)throw std::runtime_error("invalid input");
            q.push_back(x);
            truth.push_back(r<=x.k);
        }
        if(!f.eof())throw std::runtime_error("invalid flow");
    }
};

struct Config {
    std::string name;
    int radius=-1,limit=-1;
    size_t budget=65536;
    bool admit=true;
    explicit Config(const std::string& id):name(id){
        if(name.starts_with("front") || name.starts_with("fix")){
            limit=-2;
            auto delim=name.find('-');
            budget=1024*std::stoul(name.substr(delim+1));
            if(name.starts_with("fix"))radius=name[3]-'0';
        }
        if(name.starts_with("bare")){budget=0;limit=std::stoi(name.substr(4));}
        if(name=="plain")admit=false;
        if(name.starts_with("h"))radius=std::stoi(name.substr(1));
        if(name.starts_with("cap"))limit=std::stoi(name.substr(3));
        if(name.starts_with("mem") && name!="memo")budget=1024*std::stoul(name.substr(3));
    }
};
struct Outcome {
    AdaptiveStats stats;
    uint64_t work=0,paid=0;
    int depth=-1;
    size_t bytes=0;
    Time build=0,first=0,replay=0,p95=0,worst=0;
};

template<bool Diagnostic>
void measure(const Graph& g,Node s,const Stream& flow,const Stream& warm,
             const Config& config,int round,const std::string& profile,bool heated){
    const size_t n=flow.q.size();
    std::vector<uint8_t> answers(n);
    std::vector<Time> timings(Diagnostic?n:0);
    Outcome z;
    const auto& m=config.name;
    auto start=Clock::now();
    auto run=[&](auto query,auto bytes,auto finish){
        z.build=elapsed(start);
        if(heated){
            for(size_t i=0;i<warm.q.size();++i)
                if(query(warm.q[i])!=warm.truth[i])throw std::runtime_error("warm mismatch");
            z.stats={};
        }
        auto begin=Clock::now();
        for(size_t i=0;i<n;++i){
            if constexpr(Diagnostic){
                auto a=Clock::now();
                answers[i]=query(flow.q[i]);
                timings[i]=elapsed(a);
            } else answers[i]=query(flow.q[i]);
        }
        z.first=elapsed(begin);
        if(answers!=flow.truth)throw std::runtime_error("first mismatch");
        finish();
        z.bytes=bytes();
        if constexpr(Diagnostic){
            std::sort(timings.begin(),timings.end());
            z.p95=timings[(95*n-1)/100];
            z.worst=timings.back();
        } else {
            auto replay=Clock::now();
            for(size_t i=0;i<n;++i)answers[i]=query(flow.q[i]);
            z.replay=elapsed(replay);
            if(answers!=flow.truth)throw std::runtime_error("replay mismatch");
        }
    };
    auto empty=[]{};
    if(m=="direct"){
        auto row=RankBuilder(g).build(s,6);
        run([&](const Query& q){return row.allows(q);},[&]{return row.bytes()+sizeof(row);},empty);
    } else if(m=="bi"){
        Search bi(g);
        run([&](const Query& q){return bi.run(q,true);},[&]{return bi.bytes();},empty);
    } else if(m=="sparse"){
        SparseSearch bi(g);
        run([&](const Query& q){return bi.run(q);},[&]{return bi.bytes();},empty);
    } else if(m=="dag"){
        FirstArrival idx(g,s,6);
        Search bi(g);
        run([&](const Query& q){
            int a=idx.decide(q.t,q.failed,q.k);
            return a==-1?bi.run(q,true):bool(a);
        },[&]{return idx.bytes()+bi.bytes();},empty);
    } else if(m=="rbfs"){
        ReverseBFS row(g,s,6);
        run([&](const Query& q){return row.allows(q);},[&]{return row.bytes();},empty);
    } else if(m=="memo" || m=="endpoint"){
        Demand row(g,s,6,config.budget/12,m=="memo");
        run([&](const Query& q){return row.allows(q);},[&]{return row.bytes();},empty);
    } else if(m=="guard"){
        Budgeted<FirstArrival,SparseSearch> row(g,s,6,config.budget,config.limit,config.admit);
        run([&](const Query& q){return row.allows(q,Diagnostic?&z.stats:nullptr);},
            [&]{return row.bytes();},empty);
    } else {
        Radius row(g,s,6,config.budget,config.limit,config.admit,config.radius);
        run([&](const Query& q){return row.allows(q,Diagnostic?&z.stats:nullptr);},
            [&]{return row.bytes();},[&]{
                z.depth=row.prefix().radius;
                z.work=row.prefix().work;
                z.paid=row.prefix().paid;
                if(z.work>65536 || (config.radius<0 && z.work>z.paid/4))std::abort();
            });
    }
    rusage ru{};
    getrusage(RUSAGE_SELF,&ru);
    auto& a=z.stats;
    std::cout<<s<<'\t'<<profile<<'\t'<<n<<'\t'<<m<<'\t'<<round<<'\t'<<heated<<'\t'
             <<z.build<<'\t'<<z.first<<'\t'<<z.replay<<'\t'<<z.p95<<'\t'<<z.worst<<'\t'
             <<z.bytes<<'\t'<<ru.ru_maxrss<<'\t'<<z.depth<<'\t'<<z.work<<'\t'<<z.paid
             <<'\t'<<a.unresolved<<'\t'<<a.blocked<<'\t'<<a.hits<<'\t'<<a.scans<<'\t'
             <<a.fallback<<'\t'<<a.abandoned<<'\t'<<a.writes<<'\t'<<a.rejected<<std::endl;
}

std::vector<std::string> split(const std::string& text){
    std::istringstream in(text);
    std::vector<std::string> output;
    for(std::string word;std::getline(in,word,',');)output.push_back(word);
    return output;
}
int main(int argc,char** argv){
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    auto methods=split(argv[3]);
    int rounds=std::stoi(argv[4]);
    for(int i=5;i<argc;++i){
        auto parts=split(argv[i]);
        Node s=std::stoul(parts[0]);
        Stream warm(g,s,parts[1]+"/warm.tsv");
        for(size_t b=2;b<parts.size();++b){
            Stream flow(g,s,parts[1]+"/"+parts[b]+".tsv");
            if(flow.q.empty())continue;
            for(int r=-1;r<rounds;++r)for(size_t j=0;j<methods.size();++j){
                Config config(methods[(s+j+r+1)%methods.size()]);
                for(bool heated:{false,true}){
                    if(heated && (parts[b]!="paired" || warm.q.empty() || r<0))continue;
                    auto pid=fork();
                    if(!pid){
                        if(r<0)measure<true>(g,s,flow,warm,config,r,parts[b],heated);
                        else measure<false>(g,s,flow,warm,config,r,parts[b],heated);
                        _exit(0);
                    }
                    int status;
                    if(pid<0 || waitpid(pid,&status,0)!=pid || status)return 1;
                }
            }
        }
    }
}
