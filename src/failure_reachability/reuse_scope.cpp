// Separate repeated work inside one query from work shared by different
// queries. Use independent counting and timing passes.
#include "demand.hpp"
#include <iostream>
#include <map>
#include <chrono>

using namespace failure_reach;
struct Cell {
    Edge edge=UINT32_MAX;
    Node target=0;
    int low=-1,high=7;
    size_t negative=0,positive=0;
};
struct Probe {
    const FirstArrival& dag;
    const khop::Adjacency& in;
    std::vector<Cell> slots;
    int policy;
    Count scanned=0,within=0,cross=0,internal=0;
    Probe(const FirstArrival& d,const Graph& g,int p):dag(d),in(g.side[0]),slots(4096),policy(p){}
    Cell& cell(Edge e,Node t){
        Cell& x=slots[(uint64_t(e)*2654435761u+t)%slots.size()];
        if(x.edge!=e || x.target!=t)x={e,t};
        return x;
    }
    template<bool CountWork>
    bool solve(const Query& q,Node t,int k,size_t request){
        int a=dag.decide(t,q.failed,k);
        if(a>=0)return a;
        auto& before=cell(q.failed,t);
        const auto written=k<=before.low?before.negative:k>=before.high?before.positive:0;
        if(written && (policy || written==request)){
            if constexpr(CountWork){
                if(written==request)++within;
                else {++cross;internal+=k<q.k;}
            }
            return k>=before.high;
        }
        bool ok=false,skip=q.v==t;
        for(Edge j=in.offsets[t];j<in.offsets[t+1];++j){
            if constexpr(CountWork)++scanned;
            Node u=in.neighbors[j];
            if(skip && u==q.u){skip=false;continue;}
            if(solve<CountWork>(q,u,k-1,request)){ok=true;break;}
        }
        auto& after=cell(q.failed,t);
        if(ok && (k<after.high || !policy)){after.high=k;after.positive=request;}
        if(!ok && (k>after.low || !policy)){after.low=k;after.negative=request;}
        return ok;
    }
};

int main(int argc,char** argv){
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    for(int i=3;i<argc;++i){
        std::ifstream f(argv[i]);
        std::string header;
        std::getline(f,header);
        std::vector<Query> flow;
        std::vector<uint8_t> truth;
        std::map<Node,FirstArrival> dag;
        Query q;
        int d,r;
        while(f>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>d>>r){
            flow.push_back(q);
            truth.push_back(r<=q.k);
            dag.try_emplace(q.s,g,q.s,6);
        }
        if(!f.eof())return 1;
        std::array<Count,5> totals{};
        std::array<std::array<int64_t,2>,5> times{};
        std::vector<uint8_t> result(flow.size());
        for(int round=-1;round<5;++round)for(int j=0;j<2;++j){
            int policy=(round+1+j+i)%2;
            std::map<Node,Probe> rows;
            for(const auto& [s,first]:dag)rows.try_emplace(s,first,g,policy);
            auto replay=[&]<bool stats>(){
                for(size_t idx=0;idx<flow.size();++idx){
                    const auto& x=flow[idx];
                    result[idx]=rows.at(x.s).solve<stats>(x,x.t,x.k,idx+1);
                }
            };
            if(round<0){
                replay.template operator()<true>();
                for(const auto& [s,p]:rows){
                    totals[policy]+=p.scanned;
                    if(policy){totals[2]+=p.within;totals[3]+=p.cross;totals[4]+=p.internal;}
                }
            }else{
                using Clock=std::chrono::steady_clock;
                auto start=Clock::now();
                replay.template operator()<false>();
                times[round][policy]=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
            }
            if(result!=truth)return 2;
        }
        std::cout<<(i-3);
        for(auto a:totals)std::cout<<'\t'<<a;
        for(auto pair:times)for(auto ns:pair)std::cout<<'\t'<<ns;
        std::cout<<'\n';
    }
}
