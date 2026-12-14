#include "layer_flow.hpp"
#include "forward_truth.hpp"
#ifndef CHECK_ONLY
#include "layer_policy.hpp"
#endif

void check(const Graph& g,const Stream& flow){
    for(size_t i=0;i<flow.q.size();i+=128){
        auto end=flow.q.begin()+std::min(i+128,flow.q.size());
        auto ans=forward_truth(g,{flow.q.begin()+i,end});
        if(!std::equal(ans.begin(),ans.end(),flow.truth.begin()+i))throw std::runtime_error("truth");
    }
}

int main(int argc,char** argv){
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    Node s=std::stoul(argv[5]);
#ifndef CHECK_ONLY
    std::cout<<"graph\tsplit\tsource\tprofile\ti\tk\th\twork\tnext\tscans\tprobes\tfallback\troot\tboundary\ttight\tblocked\tfront_scans\n";
#endif
    for(int f=7;f<argc;++f){
        Stream a(g,s,std::string(argv[6])+"/"+argv[f]+".tsv");
#ifdef CHECK_ONLY
        check(g,a);
        std::cout<<argv[3]<<'\t'<<s<<'\t'<<argv[f]<<'\t'<<a.q.size()<<'\n';
#else
        std::vector<LayerTrace> prev(a.q.size());
        for(int h=0;h<=6;++h){
            Layer row(g,s,h,-1,4,1024),front(g,s,h,-1,4,-2);
            for(size_t i=0;i<a.q.size();++i){
                const auto& q=a.q[i];
                LayerTrace t{},v{};
                if(row.allows(q,&t)!=a.truth[i] || front.allows(q,&v)!=a.truth[i])
                    throw std::runtime_error("trace answer");
                if(h && row.work()>0 && prev[i].depth<t.depth &&
                   prev[i].scans<t.scans+prev[i].credit_tight)
                    throw std::runtime_error("credit bound");
                prev[i]=t;
                std::cout<<argv[3]<<'\t'<<argv[4]<<'\t'<<s<<'\t'<<argv[f]<<'\t'<<i+1<<'\t'<<q.k
                    <<'\t'<<h<<'\t'<<row.work()<<'\t'<<t.next_cost<<'\t'<<t.scans<<'\t'<<t.probes
                    <<'\t'<<t.fallback<<'\t'<<t.credit_root<<'\t'<<t.credit_boundary<<'\t'<<t.credit_tight
                    <<'\t'<<t.blocked<<'\t'<<v.scans<<'\n';
            }
        }
#endif
    }
}
