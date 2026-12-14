#include "../src/failure_reachability/layer_policy.hpp"
#include <iostream>
#include <random>

namespace {
using namespace failure_reach;
using Arc=std::pair<Node,Node>;
uint64_t graphs=0,positions=0,adjacent=0,trajectories=0,requests=0,growth=0;
uint64_t boundary_extra=0,tight_extra=0;
std::mt19937 rng(84271);
void require(bool condition,const char* why) {
    if(!condition)throw std::logic_error(why);
}

// Independent shortest distances, using only arcs grouped stably by tail.
std::vector<int> distance(Node n,const std::vector<Arc>& arcs,Node s,Edge failed,bool reverse=false) {
    std::vector<int> d(n,max_hops+1);
    d[s]=0;
    for(int k=1;k<=max_hops;++k)
        for(Edge e=0;e<arcs.size();++e)if(e!=failed) {
            auto [u,v]=arcs[e];
            if(reverse)std::swap(u,v);
            if(d[u]==k-1 && d[v]>k)d[v]=k;
        }
    return d;
}

struct Request {Query q; int original,deleted;};
struct Cost {
    uint64_t scans,probes,signal[3];
    bool fallback,unresolved;
};

void check(const Graph& g,Node s,const std::vector<Request>& cases,int cap) {
    std::array<std::vector<Cost>,7> fixed;
    std::array<uint64_t,7> built{},total{};
    SparseSearch direct(g);
    for(int h=0;h<=6;++h) {
        Layer row(g,s,h,-1,1,cap);
        built[h]=total[h]=row.work();
        require(row.radius()==h || row.radius()==6,"early depth");
        fixed[h].reserve(cases.size());
        for(size_t i=0;i<cases.size();++i) {
            const auto& [q,d,r]=cases[i];
            const int want=d>row.radius() ? (q.k<=row.radius()?0:-2) :
                           d>q.k ? 0 : d==r ? 1 : d==q.k ? 0 : -1;
            const auto& index=row.prefix();
            require(index.lookup(q.t,q.failed,q.k)==want && index.contains(q.t)==(d<=row.radius()),
                    "dominator or reached set");
            LayerTrace tr;
            require(row.allows(q,&tr)==(q.k>=r),"fixed answer");
            require(tr.probes<=unsigned(cap) && (!tr.fallback || tr.probes==unsigned(cap)),"cap");
            if(tr.fallback) {
                require(direct.run(q)==(q.k>=r) && tr.scans==tr.probes+direct.scans,"restart");
                require(tr.credit_tight==tr.credit_root,"partial subtree credited");
            } else require(tr.scans==tr.probes,"scan count");
            require(tr.credit_root<=tr.credit_boundary && tr.credit_boundary<=tr.credit_tight &&
                    tr.credit_tight<=tr.scans,"overlapping credit");
            total[h]+=tr.scans;
            fixed[h].push_back({tr.scans,tr.probes,{tr.credit_root,tr.credit_boundary,tr.credit_tight},
                                bool(tr.fallback),want<0 && !tr.blocked});
            if(h>0) {
                auto prev=fixed[h-1][i];
                require(tr.scans+prev.signal[2]<=prev.scans,"credit exceeds counterfactual savings");
                ++adjacent;
                boundary_extra+=prev.signal[1]>prev.signal[0];
                tight_extra+=prev.signal[2]>prev.signal[1];
            }
        }
    }
    const auto optimum=*std::min_element(total.begin(),total.end());
    for(int mode=0;mode<=4;++mode)for(bool immediate:{false,true}) {
        int init=(mode+cap)%3;
        int lambda=immediate?4:1;
        Layer row(g,s,init,mode,lambda,cap,immediate),untimed(g,s,init,mode,lambda,cap,immediate);
        uint64_t charged=0,spent=0,account=0;
        int depth=row.radius();
        std::vector<int> used;
        auto step=[&] {
            if(depth==6 || account<uint64_t(lambda)*(built[depth+1]-built[depth]))return;
            account=0;
            ++depth;
            while(depth<6 && built[depth+1]==built[depth])++depth;
            ++growth;
        };
        for(size_t i=0;i<cases.size();++i) {
            const auto& [q,d,r]=cases[i];
            if(!immediate && fixed[depth][i].unresolved)step();
            LayerTrace tr;
            require(row.allows(q,&tr)==(r<=q.k) && untimed.allows(q)==(r<=q.k),"online result");
            const auto& a=fixed[depth][i];
            require(tr.depth==unsigned(depth) && a.scans==tr.scans &&
                    tr.credit_root==a.signal[0] && tr.credit_boundary==a.signal[1] &&
                    tr.credit_tight==a.signal[2],"fixed vs dynamic work");
            used.push_back(depth);
            spent+=a.scans;
            uint64_t delta=mode>=2?a.signal[mode-2]:mode==1 && a.fallback?a.scans-a.probes:a.scans;
            charged+=delta;
            if(depth<6)account+=delta;
            if(immediate)step();
            require(row.radius()==depth && row.work()==built[depth] && row.credit()==account &&
                    untimed.credit()==account && untimed.radius()==depth && untimed.work()==row.work() &&
                    untimed.bytes()==row.bytes(),"growth schedule or trace drift");
            require(lambda*(row.work()-built[init])<=charged && row.work()<=65536,"overdraft");
        }
        uint64_t delay=0;
        for(size_t i=0;i<cases.size();++i)for(int h=used[i];h<depth;++h)
            delay+=fixed[h][i].scans-fixed[h+1][i].scans;
        require(spent+row.work()-optimum==total[depth]-optimum+delay,"regret identity");
        trajectories++;
        requests+=cases.size();
    }
}

void enumerate(Node n,std::vector<Arc> arcs) {
    ++graphs;
    const Graph g(n,arcs);
    std::stable_sort(arcs.begin(),arcs.end(),[](Arc a,Arc b){return a.first<b.first;});
    for(Node s=0;s<n;++s) {
        auto d=distance(n,arcs,s,UINT32_MAX);
        std::vector<Request> cases;
        for(Edge e=0;e<arcs.size();++e) {
            auto [u,v]=arcs[e];
            auto r=distance(n,arcs,s,e);
            for(Node t=0;t<n;++t) {
                require(r[t]==distance(n,arcs,t,e,true)[s],"truth disagreement");
                for(int k=0;k<=6;++k)cases.push_back({{s,t,k,u,v,e},d[t],r[t]});
            }
        }
        positions+=cases.size();
        std::shuffle(cases.begin(),cases.end(),rng);
        for(int cap:{0,1,1024})check(g,s,cases,cap);
    }
}

void evidence() {
    // Reverse order at 1 is 2,0. The failed first branch 2<-4 costs one
    // edge. A surviving tight arc 0->1 covers both branches at once.
    Graph g(5,{{2,1},{0,1},{0,3},{4,2},{3,4}});
    const Query q{0,1,2,0,3,1};
    LayerTrace t;
    Layer observed(g,0,0,4,1,3);
    require(observed.allows(q,&t) && t.scans==3 && t.credit_boundary==1 &&
            t.credit_tight==3 && t.credit_root==0,"nested intervals");
    require(observed.radius()==0 && observed.credit()==3,"extension before next request");
    const Query trivial{0,0,0,0,3,1};
    require(observed.allows(trivial) && observed.radius()==0,"extension on resolved request");
    require(observed.allows(q,&t) && !t.scans && t.depth==1 && !observed.credit(),
            "one deferred layer");
    Layer interrupted(g,0,0,4,1,2);
    require(interrupted.allows(q,&t) && t.fallback && t.probes==2 && !t.credit_tight,
            "abandoned child");
    // Two possible continuations of a fixed-six stream have identical
    // per-request prefixes. The root-only rule cannot pay for layer one.
    Graph chain(8,{{0,1},{0,7},{1,2},{2,3},{3,4},{4,5},{5,6}});
    Query six{0,6,6,0,7,1};
    Layer root(chain,0,0,2,1,16);
    for(int i=0;i<8;++i)require(root.allows(six) && !root.credit() && !root.radius(),"root startup");
    auto replay=[&](const std::vector<Query>& flow) {
        Layer learner(chain,0,0,3,1,16);
        std::vector<uint64_t> state;
        for(auto request:flow) {
            bool answer=learner.allows(request,&t);
            state.insert(state.end(),{uint64_t(answer),t.depth,t.scans,t.credit_boundary,
                                      learner.credit(),learner.work()});
        }
        require(learner.radius()>0,"fixed-six startup");
        return state;
    };
    const Query damaged{0,6,6,0,1,0};
    auto a=replay({six,six,six,damaged});
    auto b=replay({six,six,six,six,damaged});
    require(std::equal(a.begin(),a.begin()+18,b.begin()),"suffix changed past decisions");
}

void limits() {
    for(unsigned count:{65533,65534,65535}) {
        std::vector<Arc> edges{{0,1},{0,2}};
        edges.insert(edges.end(),count,{1,3});
        Graph g(4,edges);
        Layer row(g,0,6,-1,1,1);
        require(row.work()==(count>65534?2:2+count),"construction limit");
        require(row.prefix().last_nonempty()==(count>65534?1:2),"last nonempty layer");
        require(row.radius()==(count>65534?1:6),"logical closure");
        require(row.allows({0,3,2,0,2,1}) && !row.allows({0,3,2,0,1,0}),"failure at cap");
    }
    // Two incoming edges; completing the proof on the final one is not an abort.
    Graph g(4,{{0,2},{0,3},{2,1},{3,1}});
    for(int cap:{0,1,2,3}) {
        Layer row(g,0,1,-1,1,cap);
        LayerTrace tr;
        require(row.allows({0,1,2,2,1,2},&tr) && tr.fallback==unsigned(cap<2) &&
                tr.credit_root==tr.scans,"exact probe limit");
    }
}
}

int main() {
    limits();
    evidence();
    for(int code=0;code<4096;++code) {
        unsigned b=code;
        std::vector<Arc> edges;
        for(Node u=0;u<4;++u)for(Node v=0;v<4;++v)if(u!=v) {
            if(b&1)edges.emplace_back(u,v);
            b>>=1;
        }
        enumerate(4,edges);
    }
    for(int code=0;code<729;++code) {
        int b=code;
        std::vector<Arc> edges;
        for(Node u=0;u<3;++u)for(Node v=0;v<3;++v)if(u!=v) {
            for(int j=0;j<b%3;++j)edges.emplace_back(u,v);
            b/=3;
        }
        enumerate(3,edges);
    }
    for(int i=0;i<32;++i) {
        Node n=3+rng()%8;
        std::vector<Arc> edges{{0,0},{0,1},{0,1},{1,2},{2,0}};
        for(Node j=0;j<2*n;++j)edges.emplace_back(rng()%n,rng()%n);
        std::shuffle(edges.begin(),edges.end(),rng);
        enumerate(n,edges);
    }
    require(boundary_extra && tight_extra && growth,"unexercised evidence");
    std::cout<<"graphs="<<graphs<<" positions="<<positions<<" adjacent="<<adjacent
             <<" trajectories="<<trajectories<<" online="<<requests<<" growth="<<growth
             <<" boundary_extra="<<boundary_extra<<" tight_extra="<<tight_extra<<'\n';
}
