#include "replacement_layout.hpp"
#include "../baselines/failure/subtree.hpp"
#include "../baselines/failure/support_repair.hpp"
#include "online_fault_cache.hpp"
#include <chrono>
#include <filesystem>
#include <iostream>
#include <random>
#include <set>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>
#include <unordered_map>

namespace {
using namespace failure_reach;
using namespace fault_baseline;
using Clock=std::chrono::steady_clock;
const std::array<std::string,3> builders{"direct","support","subtree"};
const std::array<size_t,3> sizes{128,512,2048};
constexpr unsigned scan_budget=4096;
int64_t elapsed(Clock::time_point then) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-then).count();
}
void fork_one(auto run) {
    pid_t pid=fork();
    if (pid<0) throw std::runtime_error("fork");
    if (!pid) {run(); _exit(0);}
    int status=0;
    if (waitpid(pid,&status,0)!=pid || status) throw std::runtime_error("child failed");
}
struct Probe {
    unsigned arcs=0,found=0,multiple=0;
    bool truncated=false;
    double ratio() const {return found ? double(multiple)/found : -1;}
};
Probe two_layers(const Graph& g,Node s) {
    // FIFO discovery makes depths exact for the scanned prefix. Counts at
    // an interrupted layer are merely sampled, so the rule can fall back.
    struct Entry {unsigned depth,support;};
    std::unordered_map<Node,Entry> seen;
    std::vector<Node> queue{s};
    seen.emplace(s,Entry{0,0});
    Probe result;
    const auto& out=g.side[1];
    for (size_t i=0;i<queue.size();++i) {
        const Node u=queue[i];
        unsigned next=seen.at(u).depth+1;
        if (next>2) break;
        for (Edge e=out.offsets[u];e<out.offsets[u+1];++e) {
            if (result.arcs==scan_budget) {
                result.truncated=true;
                return result;
            }
            ++result.arcs;
            const Node v=out.neighbors[e];
            auto [at,fresh]=seen.try_emplace(v,Entry{next,0});
            if (fresh) {++result.found; queue.push_back(v);}
            if (at->second.depth==next && ++at->second.support==2) ++result.multiple;
        }
    }
    return result;
}
struct Rule {
    std::string feature;
    double threshold;
    int lower,upper,fallback;
    int choose(double value) const {
        return value<0 ? fallback : (value<=threshold ? lower : upper);
    }
};
RankRow build(const Graph& g, Node s,int method,RankBuildStats* direct=nullptr,
              SupportRepairStats* support=nullptr) {
    if (method==0) {
        RankBuilder builder(g);
        if (direct) return builder.build<true,false,false,true>(s,max_hops,direct);
        return builder.build(s,max_hops);
    }
    std::vector<Node> reached;
    ReplacementTable t;
    if (method==2) t=SubtreeSSRP(g,s).build(&reached);
    else if (support) t=SupportRepair(g,s).build<true>(&reached,support);
    else t=SupportRepair(g,s).build(&reached);
    return encode_replacements(g,s,t,reached);
}
uint64_t signature(const Graph& g,const RankRow& row,uint64_t& reached) {
    uint64_t hash=14695981039346656037ULL;
    auto add=[&](uint32_t x) {hash=(hash^x)*1099511628211ULL;};
    for (Node v=0;v<g.n;++v) if (auto* r=row.lookup(v)) {
        ++reached;
        add(v); add(r->first); add(r->size);
        for (unsigned i=0;i<r->size;++i) {add(r->edges[i]); add(r->last[i]);}
    }
    return hash;
}

class Oracle {
    std::vector<unsigned> seen;
    unsigned epoch=0;
    std::vector<Node> queue;
public:
    explicit Oracle(Node n):seen(n) {}
    bool answers(const Graph& g,const Query& q) {
        if(q.s==q.t) return true;
        const auto& out=g.side[1];
        ++epoch;
        queue.assign(1,q.s);
        seen[q.s]=epoch;
        size_t begin=0;
        for(int d=0;d<q.k && begin<queue.size();++d) {
            const size_t end=queue.size();
            for (;begin<end;++begin) {
                Node v=queue[begin];
                for(Edge e=out.offsets[v];e<out.offsets[v+1];++e) if(e!=q.failed) {
                    Node t=out.neighbors[e];
                    if(t==q.t) return true;
                    if(seen[t]!=epoch) {seen[t]=epoch; queue.push_back(t);}
                }
            }
        }
        return false;
    }
};

void construction(const Graph& g,const std::vector<Node>& roots,const char* path,
                  const std::vector<Rule>& rules) {
    std::ofstream(path)<<"source\tround\tvariant\tmethod\twall_ns\tprobe_ns\tarcs\tfound\tmulti\ttruncated\tindex_B\t"
        "signature\treached\tdirect_scans\tball_edges\ttight_edges\taffected\tboundary\trepair\tsupport_scans\toracle_checks\n";
    for (Node s:roots) {
        for (int round=-1;round<5;++round) {
            const int methods=round<0 ? 3 : 3+int(rules.size());
            for (int j=0;j<methods;++j) fork_one([&,variant=(j+round+1+s%methods)%methods] {
                RankBuildStats direct{};
                SupportRepairStats support{};
                Probe probe{};
                int64_t probe_ns=0;
                const auto start=Clock::now();
                if (round<0 || variant>=3) {
                    auto first=Clock::now();
                    if (round<0 || rules[variant-3].feature=="ratio") probe=two_layers(g,s);
                    probe_ns=elapsed(first);
                }
                int method=variant;
                if (variant>=3) {
                    const auto& rule=rules[variant-3];
                    double value=rule.feature=="ratio" ? (probe.truncated ? -1 : probe.ratio())
                                                      : g.side[1].degree(s);
                    method=rule.choose(value);
                }
                auto row=build(g,s,method,round<0?&direct:nullptr,round<0?&support:nullptr);
                auto wall=elapsed(start);
                uint64_t reached=0,hash=0;
                unsigned checks=0;
                if (round<0) {
                    hash=signature(g,row,reached);
                    Oracle oracle(g.n);
                    Tree tree(g,s,max_hops);
                    std::mt19937 rnd(s+1717);
                    const auto& out=g.side[1];
                    for(unsigned q=0;q<18;++q) {
                        Node t=tree.queue[rnd()%tree.queue.size()];
                        Node u=tree.distance[t]>0 ? tree.parent[t] : s;
                        if(!out.degree(u)) continue;
                        Edge e=tree.distance[t]>0 ? tree.link[t] : out.offsets[u];
                        Query item{s,t,2+2*int(q%3),u,out.neighbors[e],e};
                        if(row.allows(item)!=oracle.answers(g,item)) throw std::runtime_error("construction oracle mismatch");
                        ++checks;
                    }
                }
                std::ofstream out(path,std::ios::app);
                out<<s<<'\t'<<round<<'\t'<<variant<<'\t'<<builders[method]<<'\t'<<wall<<'\t'<<probe_ns<<'\t'
                   <<probe.arcs<<'\t'<<probe.found<<'\t'<<probe.multiple<<'\t'<<probe.truncated<<'\t'
                   <<row.bytes()+sizeof(RankRow)+sizeof(Node)<<'\t'<<hash<<'\t'<<reached<<'\t'<<direct.scans<<'\t'
                   <<support.ball_edges<<'\t'<<support.tight_edges<<'\t'<<support.affected_targets<<'\t'
                   <<support.boundary_scans<<'\t'<<support.repair_scans<<'\t'<<support.support_scans<<'\t'<<checks<<'\n';
                out.close(); if(!out) throw std::runtime_error("construction output");
            });
        }
    }
}

struct Request {
    Query q;
    bool yes;
};
using Stream=std::vector<Request>;
std::string name(const char* folder,Node source,int stream,int period) {
    return std::string(folder)+"/"+std::to_string(source)+"-"+std::to_string(stream)+"-"+std::to_string(period)+".tsv";
}
constexpr auto query_header="source\ttarget\tk\tfailed\tfrom\tto\toriginal_yes\tdeleted_yes";
void generate(const Graph& g,const std::vector<Node>& roots,const char* folder) {
    const auto& out=g.side[1];
    std::vector<Node> edge_heads(g.side[1].neighbors.size());
    for(Node u=0;u<g.n;++u) std::fill(edge_heads.begin()+out.offsets[u],edge_heads.begin()+out.offsets[u+1],u);
    for (Node s:roots) {
        const Tree tree(g,s,max_hops);
        Oracle oracle(g.n);
        std::array<std::set<std::pair<Node,Edge>>,3> seen;
        for(int kind=0;kind<2;++kind) {
            for (int period=0;period<2;++period) {
                std::mt19937 rng((period ? 427037 : 427033)+s);
                auto pick=[&](size_t n){return std::uniform_int_distribution<size_t>(0,n-1)(rng);};
                std::ofstream f(name(folder,s,kind,period));
                f<<query_header<<'\n';
                for (size_t i=0;i<sizes.back();++i) {
                    const size_t band=i%3;
                    const int k=2+2*band;
                    const size_t bound=std::partition_point(tree.queue.begin(),tree.queue.end(),
                        [&](Node v){return tree.distance[v]<=k;})-tree.queue.begin();
                    auto& prior=seen[band];
                    if(kind && bound<=1) break;
                    auto admissible=[&](Node t,Edge e) {
                        // Partition scarce witness pairs before sampling so the
                        // earlier period cannot consume the later period's supply.
                        uint64_t code=(uint64_t(t)<<32)|e;
                        code=(code^(code>>30))*0xbf58476d1ce4e5b9ULL;
                        code=(code^(code>>27))*0x94d049bb133111ebULL;
                        return (!kind || int((code^(code>>31))&1)==period) && prior.emplace(t,e).second;
                    };
                    auto emit=[&](Node t,Edge e) {
                        const Query q{s,t,k,edge_heads[e],out.neighbors[e],e};
                        bool original=tree.distance[t]>=0 && tree.distance[t]<=k;
                        bool deleted=original && oracle.answers(g,q);
                        f<<s<<'\t'<<t<<'\t'<<k<<'\t'<<e<<'\t'<<q.u<<'\t'<<q.v<<'\t'<<original<<'\t'<<deleted<<'\n';
                    };
                    constexpr int attempts=2048;
                    bool found=false;
                    for(int attempt=0;attempt<attempts;++attempt) {
                        Node t=kind ? tree.queue[1+pick(bound-1)] : pick(g.n);
                        Edge e=pick(out.neighbors.size());
                        if(kind) {
                            Node v=t;
                            for(size_t j=pick(tree.distance[t]);j>0;--j) v=tree.parent[v];
                            e=tree.link[v];
                        }
                        if(!admissible(t,e)) continue;
                        emit(t,e);
                        found=true;
                        break;
                    }
                    if(kind && !found) {
                        for(size_t j=1;j<bound && !found;++j) {
                            Node t=tree.queue[j];
                            for(Node v=t;v!=s;v=tree.parent[v]) if(admissible(t,tree.link[v])) {
                                emit(t,tree.link[v]);
                                found=true;
                                break;
                            }
                        }
                    }
                    if(!found) break;
                }
                f.close();
                if(!f) throw std::runtime_error("cannot write request stream");
            }
        }
    }
}
Stream load(const std::string& path, Node source) {
    std::ifstream f(path);
    std::string header;
    std::getline(f,header);
    if(header!=query_header) throw std::runtime_error("wrong request header");
    Stream rows;
    int original,yes;
    Query q;
    while(f>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>original>>yes) {
        if(q.s!=source || yes>original) throw std::runtime_error("invalid request");
        rows.push_back({q,bool(yes)});
    }
    if(!f.eof()) throw std::runtime_error("invalid request file");
    return rows;
}
constexpr std::array<std::string_view,4> modes{"build","bidirectional","online-lru","grouped"};
void run_window(const Graph& g,Node s,const Stream& stream,int limit,int method,
                int round,int kind,int period,size_t n,const char* path) {
    std::vector<uint8_t> answers(n);
    const auto start=Clock::now();
    int64_t init_ns=0,query_ns=0;
    size_t hits=0;
    auto scan=[&](auto solve) {
        init_ns=elapsed(start);
        const auto begin=Clock::now();
        for(size_t i=0;i<n;++i) answers[i]=solve(stream[i].q);
        query_ns=elapsed(begin);
    };
    if (method==0) {
        auto index=build(g,s,limit);
        scan([&](const Query& q){return index.allows(q);});
    } else if (method==1) {
        Search search(g);
        scan([&](const Query& q){return search.run(q,true);});
    } else {
        std::vector<size_t> order(n);
        std::iota(order.begin(),order.end(),0);
        std::stable_sort(order.begin(),order.end(),[&](size_t a,size_t b){
            return fault_key(stream[a].q)<fault_key(stream[b].q);
        });
        FaultBall ball;
        Search point(g);
        for(size_t first=0;first<n;) {
            size_t last=first+1;
            const auto& q=stream[order[first]].q;
            while(last<n && fault_key(stream[order[last]].q)==fault_key(q)) ++last;
            if(last==first+1) {
                answers[order[first]]=point.run(q,true);
            } else {
                ball.fill(g,q);
                hits+=last-first-1;
                for(size_t i=first;i<last;++i) {
                    const auto& request=stream[order[i]].q;
                    answers[order[i]]=ball.depth[request.t]<=request.k;
                }
            }
            first=last;
        }
        query_ns=elapsed(start);
    }
    for(size_t i=0;i<n;++i) if(answers[i]!=stream[i].yes) throw std::runtime_error("incorrect workload answer");
    std::ofstream out(path,std::ios::app);
    out<<s<<'\t'<<kind<<'\t'<<period<<'\t'<<n<<'\t'<<round<<'\t'<<modes[method]<<'\t'<<init_ns<<'\t'<<query_ns<<'\t'<<hits<<'\n';
    out.close(); if(!out) throw std::runtime_error("cannot save window timing");
}
void windows(const Graph& g,const std::vector<Node>& roots,const char* folder,const char* path,int method,int shard) {
    std::ofstream(path)<<"source\tflow\twindow\tqueries\tround\tmethod\tbuild_ns\tquery_ns\thits\n";
    for (Node s:roots) for (int kind=0;kind<2;++kind) for(int period=0;period<2;++period) {
        if(shard>=0 && shard!=2*kind+period) continue;
        auto stream=load(name(folder,s,kind,period),s);
        const auto last=std::upper_bound(sizes.begin(),sizes.end(),stream.size());
        if(last==sizes.begin()) continue;
        for (int round=0;round<5;++round) for (int i=0;i<4;++i) {
            const int variant=(round+i+s%4)%4;
            if(variant==2) {
                // Once each prefix time has been sampled, keep the same online
                // cache and continue processing. No knowledge of future keys.
                fork_one([&] {
                    std::vector<uint8_t> answers(last[-1]);
                    std::array<int64_t,sizes.size()> times{};
                    auto start=Clock::now();
                    OnlineLru lru;
                    auto init=elapsed(start);
                    auto begin=Clock::now();
                    size_t j=0;
                    std::array<size_t,sizes.size()> hits{};
                    for (auto it=sizes.begin();it!=last;++it) {
                        for(;j<*it;++j) answers[j]=lru.allows(g,stream[j].q);
                        times[it-sizes.begin()]=elapsed(begin);
                        hits[it-sizes.begin()]=lru.hits;
                    }
                    for(size_t r=0;r<j;++r)
                        if(answers[r]!=stream[r].yes) throw std::runtime_error("incorrect LRU answer");
                    std::ofstream out(path,std::ios::app);
                    for(auto it=sizes.begin();it!=last;++it)
                        out<<s<<'\t'<<kind<<'\t'<<period<<'\t'<<*it<<'\t'<<round<<"\tonline-lru\t"
                           <<init<<'\t'<<times[it-sizes.begin()]<<'\t'<<hits[it-sizes.begin()]<<'\n';
                    out.close(); if(!out) throw std::runtime_error("cannot save LRU timings");
                });
            } else for(auto it=sizes.begin();it!=last;++it)
                fork_one([&]{run_window(g,s,stream,method,variant,round,kind,period,*it,path);});
        }
    }
}
}

int main(int argc,char** argv) {
    if (argc==4 && std::string_view(argv[1])=="decision") {
        const size_t threshold=std::stoull(argv[2]);
        constexpr size_t count=1000000;
        std::ofstream out(argv[3]);
        out<<"round\tdecision_ns\n";
        for (int round=0;round<5;++round) {
            volatile size_t previous=0;
            size_t selected=0;
            const auto start=Clock::now();
            for (size_t n=0;n<count;++n) {
                previous=sizes[n%sizes.size()];
                selected+=previous>=threshold;
            }
            const auto cost=elapsed(start);
            out<<round<<'\t'<<std::max<int64_t>(1,(cost+count-1)/count)<<'\n';
            if(selected>count) throw std::logic_error("invalid decision counter");
        }
        if (!out) throw std::runtime_error("decision output");
        return 0;
    }
    if(argc<7) throw std::invalid_argument("selection MODE N EDGES ROOTS PATH [OPTIONS]");
    const auto g=Graph::load(std::stoul(argv[2]),argv[3]);
    std::ifstream source_file(argv[4]);
    std::vector<Node> roots;
    for(Node v;source_file>>v;) roots.push_back(v);
    if(!source_file.eof() || roots.empty() || *std::max_element(roots.begin(),roots.end())>=g.n)
        throw std::runtime_error("source file");
    const std::string mode=argv[1];
    if(mode=="construct") {
        std::vector<Rule> rules;
        std::ifstream f(argv[6]);
        if(!f) throw std::runtime_error("rules file");
        for(Rule r;f>>r.feature>>r.threshold>>r.lower>>r.upper>>r.fallback;) rules.push_back(r);
        construction(g,roots,argv[5],rules);
    } else if(mode=="generate") generate(g,roots,argv[5]);
    else if(mode=="window" && (argc==8 || argc==9))
        windows(g,roots,argv[5],argv[6],std::stoi(argv[7]),argc==9?std::stoi(argv[8]):-1);
    else throw std::invalid_argument("unknown operation");
}
