#include <optional>
#include "hotspot_training.hpp"
#include "frontier.hpp"
#include "filters.hpp"
#include "query_io.hpp"
#include "../benchmark_metrics.hpp"
#include <chrono>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <map>

using namespace khop;
namespace fs=std::filesystem;
using Clock=std::chrono::steady_clock;

double seconds(Clock::time_point start) {
    return std::chrono::duration<double>(Clock::now()-start).count();
}
void read_config(const fs::path& path,Node n,std::vector<Node>& roots,Config& cfg) {
    std::ifstream in(path); std::string header; std::getline(in,header);
    if (header!="root\tin\tout") throw std::runtime_error("invalid frozen radii");
    Node v; int a,b;
    while (in>>v>>a>>b) {
        if(v>=n || (!roots.empty() && roots.back()>=v) || std::min(a,b)<0 || std::max(a,b)>max_radius)
            throw std::runtime_error("invalid radius row");
        roots.push_back(v); cfg.push_back(a);cfg.push_back(b);
    }
    if(!in.eof()) throw std::runtime_error("invalid radius file");
}

// Exact representation of the allocated immutable table, for hashing outside the timed region.
void export_table(const HotIndex& index,const fs::path& path) {
    std::ofstream out(path,std::ios::binary);
    auto scalar=[&](uint64_t x){out.write(reinterpret_cast<const char*>(&x),sizeof(x));};
    scalar(index.tables.size());
    for (const auto& pair:index.tables) for (const Table* t:{&pair.first,&pair.second}) {
        scalar(t->root); scalar(t->h); scalar(t->dense);
        scalar(t->ids.size()); scalar(t->values.size());
        if (!t->ids.empty()) out.write(reinterpret_cast<const char*>(t->ids.data()),sizeof(Node)*t->ids.size());
        if (!t->values.empty()) out.write(reinterpret_cast<const char*>(t->values.data()),t->values.size());
    }
    if (!out) throw std::runtime_error("table export failed");
}
// The empty table is always available. Rank the remaining configurations from
// training traces before looking at any validation timings.
void cap_candidates(std::vector<Config>& candidates, const Graph& g, const Profiles& profiles,
                    const Histogram& hist) {
    if (candidates.size() <= 3) return;
    struct Score { size_t pos; Count gain, bytes; };
    std::vector<Score> ranked;
    for (size_t pos=1; pos<candidates.size(); ++pos) {
        const auto& cfg=candidates[pos];
        Count gain=0;
        for (size_t i=0; i<cfg.size(); ++i)
            for (int h=1; h<=cfg[i]; ++h) gain+=hist.scans[i][h];
        ranked.push_back({pos, gain, HotIndex::estimate(profiles,cfg,g.n)});
    }
    std::stable_sort(ranked.begin(),ranked.end(),[](const Score& a,const Score& b) {
        return a.gain!=b.gain ? a.gain>b.gain : a.bytes<b.bytes;
    });
    // Preserve the original validation order for the retained configurations.
    auto first=std::min(ranked[0].pos,ranked[1].pos);
    auto second=std::max(ranked[0].pos,ranked[1].pos);
    candidates={candidates.front(),candidates[first],candidates[second]};
}
void fit(const Graph& g,Search& search,const fs::path& work,const fs::path& dest,
         const std::string& method,Count cap,int fixed_k,const std::string& pool_name,
         const std::string& policy="full",const fs::path& frozen={},bool study=false,bool limit_candidates=false,bool frontier_budget=false) {
    auto train=load_queries(work/"train.tsv",g.n,fixed_k);
    auto val=frozen.empty()?load_queries(work/"validation.tsv",g.n,fixed_k):std::vector<Query>{};
    auto start=Clock::now();
    auto roots=(method=="profile" || pool_name=="trace") ? choose_roots(g,search,train) : landmarks(g);
    std::sort(roots.begin(),roots.end());
    if (method=="profile") {
        auto degree=landmarks(g); std::sort(degree.begin(),degree.end());
        std::ofstream out(dest/"hotspots.tsv");
        out<<"split\tpool\troot\tdirection\tremaining\texpansions\tdistinct_sources\tscanned_edges\ttotal_graph_scans\n";
        for (auto pool:{&roots,&degree}) for (auto split:{&train,&val}) {
            auto hist=histogram(search,*split,*pool);
            for (size_t i=0;i<hist.scans.size();++i) for(int r=1;r<=max_radius;++r)
                out<<(split==&train?"train":"validation")<<'\t'<<(pool==&roots?"trace":"degree")<<'\t'
                   <<(*pool)[i/2]<<'\t'<<(i%2?"out":"in")<<'\t'<<r<<'\t'<<hist.visits[i][r]<<'\t'
                   <<hist.sources[i][r].size()<<'\t'<<hist.scans[i][r]<<'\t'<<hist.total<<'\n';
        }
        return;
    }
    auto hist=histogram(search,train,roots);
    double training=seconds(start);
    Config chosen;
    if (!frozen.empty()) {
        std::vector<Node> fixed_roots;
        read_config(frozen,g.n,fixed_roots,chosen);
        if (fixed_roots!=roots) throw std::logic_error("fixed roots differ from training");
    }
    auto tick=Clock::now();
    int k=fixed_k>0?fixed_k:6;
    auto limits=probe_limits(hist,policy,k);
    auto p=profiles(g,roots,limits);
    double probe=seconds(tick);
    tick=Clock::now();
    auto candidates=candidates_for(g,p,hist,limits,method=="uniform",policy=="full"?max_radius:k-1,cap);
    if (limit_candidates) cap_candidates(candidates,g,p,hist);
    double choose=seconds(tick);
    if (!frozen.empty() && std::find(candidates.begin(),candidates.end(),chosen)==candidates.end())
        throw std::logic_error("fixed configuration is not a candidate");
    tick=Clock::now();
    double best=std::numeric_limits<double>::infinity();
    Count size=0;
    std::vector<std::tuple<size_t,double,double,Count>> scores;
    for(size_t i=0;frozen.empty() && i<candidates.size();++i) {
        auto tick=Clock::now();
        HotIndex index(p,candidates[i],roots,g.n);
        std::optional<FrontierSearch> frontier;
        if (frontier_budget) frontier.emplace(g,index,search,true);
        const Count bytes=index.bytes()+(frontier?frontier->extra_bytes():0);
        if (frontier_budget && bytes>cap) continue;
        double encode=seconds(tick);
        auto t=khop_bench::measure(val.size(),[&](size_t n){
            return frontier?frontier->query(val[n]).yes:index.query(search,val[n]).yes;
        });
        for(size_t n=0;n<val.size();++n) check(val[n],{bool(t.answers[n]),'F',0});
        double score=encode+1e-3*double(t.median_ns)/val.size();
        scores.emplace_back(i,encode,score,bytes);
        if (score<best || (score==best && bytes<size)) {
            best=score; chosen=candidates[i]; size=bytes;
        }
    }
    double validation=seconds(tick);
    tick=Clock::now();
    HotIndex final(p,chosen,roots,g.n);
    std::optional<FrontierSearch> frontier;
    if (frontier_budget) frontier.emplace(g,final,search,true);
    double encode=seconds(tick);
    double build=frozen.empty()?training+probe+choose+validation+encode:training+probe+encode;
    if (!study) build=seconds(start);
    if (study) {
        export_table(final,dest/"table.bin");
        if (frontier) {std::ofstream out(dest/"table.bin",std::ios::binary|std::ios::app); frontier->export_layers(out);}
        std::ofstream detail(dest/"candidates.tsv");
        detail<<"candidate\tradii\n";
        for (size_t i=0;i<candidates.size();++i) {
            detail<<i<<'\t';
            for (int h:candidates[i]) detail<<h<<' ';
            detail<<'\n';
        }
        std::ofstream dirs(dest/"directions.tsv");
        dirs<<"root\tdirection\tlimit\tchosen_h\tscans\n";
        for (size_t i=0;i<limits.size();++i) {
            auto scans=std::accumulate(p[i].scans.begin(),p[i].scans.end(),Count(0));
            dirs<<roots[i/2]<<'\t'<<(i%2?"out":"in")<<'\t'<<limits[i]<<'\t'<<chosen[i]<<'\t'<<scans<<'\n';
        }
    }
    std::ofstream stats(dest/"fit.tsv");
    Count scanned=0;
    for (const auto& direction:p) scanned+=std::accumulate(direction.scans.begin(),direction.scans.end(),Count(0));
    stats<<"build_s\tindex_bytes\tcandidates\ttraining_s\tprobe_s\tchoose_s\tvalidation_s\tencode_s\tprobe_scans\n"
         <<std::setprecision(12)<<build<<'\t'<<(final.bytes()+(frontier?frontier->extra_bytes():0))<<'\t'<<candidates.size()<<'\t'<<training<<'\t'<<probe<<'\t'
         <<choose<<'\t'<<validation<<'\t'<<encode<<'\t'<<scanned<<'\n';
    std::ofstream cfg(dest/"radii.tsv");
    cfg<<"root\tin\tout\n";
    for(size_t i=0;i<roots.size();++i) cfg<<roots[i]<<'\t'<<chosen[2*i]<<'\t'<<chosen[2*i+1]<<'\n';
    std::ofstream detail(dest/"validation.tsv");
    detail<<"candidate\tencode_s\tvalidation_cost_s\tbytes\tradii\n";
    for(auto [i,enc,cost,bytes]:scores) {
        detail<<i<<'\t'<<enc<<'\t'<<cost<<'\t'<<bytes<<'\t';
        for (int h:candidates[i]) detail<<h<<' ';
        detail<<'\n';
    }
}
struct QueryGroup {
    Count n=0, scans=0, positives=0, lookups=0, certified=0, pruned=0, unresolved=0;
};

// Replay the actual index decisions outside the timed batch. A zero decision
// from a disabled direction did not inspect a distance table.
struct LookupPolicy : PlainSearch {
    const HotIndex& index;
    const std::set<std::pair<Node,int>>& active;
    QueryGroup& group;
    LookupPolicy(const HotIndex& idx,const std::set<std::pair<Node,int>>& directions,QueryGroup& stats)
        :index(idx),active(directions),group(stats) {}
    int decide(Node u,int dir,int depth,int remaining,Node target) {
        int result=index.decide(u,dir,depth,remaining,target);
        if (result || active.count({u,dir})) {
            ++group.lookups;
            group.certified+=result>0;
            group.pruned+=result<0;
            group.unresolved+=result==0;
        }
        return result;
    }
};
template<class Fn>
void evaluate(const std::vector<Query>& qs,const fs::path& dest,Fn fn,Count bytes,double setup,bool study=false,bool transfer=false,
              Search* measured_search=nullptr,const HotIndex* index=nullptr,FrontierStats* frontier_stats=nullptr,bool* replay=nullptr) {
    auto batch=khop_bench::measure(qs.size(),[&](size_t i){return fn(qs[i]).yes;});
    // Warmed search queues and touched graph pages are resident; no replay or
    // output buffers have been allocated yet.
    Count ready_kib=measured_search ? khop_bench::rss_kib() : 0;
    std::set<std::pair<Node,int>> active;
    if (index) for (const auto& [in,out]:index->tables) {
        if (in.h) active.emplace(in.root,0);
        if (out.h) active.emplace(out.root,1);
    }
    std::ofstream answers(dest/"answers.tsv");
    answers<<"yes\n";
    if (replay) *replay=true;
    Count scans=0,certified=0;
    std::map<std::pair<int,std::string>,QueryGroup> groups;
    std::ofstream details;
    if(study) {
        details.open(dest/"details.tsv");
        details<<"yes\troute\tscans\n";
    }
    for(size_t i=0;i<qs.size();++i) {
        auto a=fn(qs[i]);
        check(qs[i],a);
        if (a.yes!=bool(batch.answers[i])) throw std::runtime_error("timed answer differs");
        answers<<int(a.yes)<<'\n';
        scans+=a.scans; certified+=(a.route=='U');
        if (study) {
            details<<a.yes<<'\t'<<a.route<<'\t'<<a.scans<<'\n';
            const auto& q=qs[i];
            auto& group=groups[{q.k,q.d<0?"unreachable":q.d>q.k?"beyond":"within"}];
            ++group.n; group.scans+=a.scans;
            group.positives+=a.yes;
            if (index && !index->tables.empty()) {
                LookupPolicy policy(*index,active,group);
                auto observed=measured_search->guided(q,policy);
                if (std::tie(observed.yes,observed.route,observed.scans)!=std::tie(a.yes,a.route,a.scans))
                    throw std::logic_error("lookup replay differs from query");
            }
        }
    }
    if (study) {
        std::ofstream detail(dest/"groups.tsv");
        detail<<"k\tclass\tqueries\tscans\n";
        std::ofstream mechanism;
        if (measured_search) {
            mechanism.open(dest/"mechanism.tsv");
            mechanism<<"k\tclass\tqueries\tpositives\tlookups\tcertified_true\tpruned\tunresolved\tscans\n";
        }
        for (int k:{2,4,6}) for (std::string name:{"within","beyond","unreachable"}) {
            auto group=groups[{k,name}];
            detail<<k<<'\t'<<name<<'\t'<<group.n<<'\t'<<group.scans<<'\n';
            if (measured_search) mechanism<<k<<'\t'<<name<<'\t'<<group.n<<'\t'<<group.positives<<'\t'
                <<group.lookups<<'\t'<<group.certified<<'\t'<<group.pruned<<'\t'<<group.unresolved<<'\t'<<group.scans<<'\n';
        }
        if(transfer) {
            std::ofstream by_k(dest/"threshold.tsv");
            by_k<<"k\tqueries\tbatch_ns\n";
            for (int k:{2,4,6}) {
                std::vector<size_t> rows;
                for(size_t i=0;i<qs.size();++i) if(qs[i].k==k) rows.push_back(i);
                if(rows.empty()) {by_k<<k<<"\t0\tNA\n";continue;}
                auto t=khop_bench::measure(rows.size(),[&](size_t i){return fn(qs[rows[i]]).yes;});
                for(size_t i=0;i<rows.size();++i) check(qs[rows[i]],{bool(t.answers[i]),'F',0});
                by_k<<k<<'\t'<<rows.size()<<'\t'<<t.median_ns<<'\n';
            }
        }
    }
    std::ofstream out(dest/"query.tsv");
    out<<"queries\tbatch_ns\tfirst_ns\trepeats\tindex_bytes\tscans\tcertified_true\tsetup_s";
    if (measured_search) out<<"\tready_rss_kib";
    if (frontier_stats) out<<"\tjumps\tfrontier_probes\tfrontier_enqueued\tfallbacks";
    out<<'\n'<<qs.size()<<'\t'<<batch.median_ns<<'\t'<<batch.first_ns<<'\t'<<batch.repeats<<'\t'<<bytes<<'\t'
       <<scans<<'\t'<<certified<<'\t'<<std::setprecision(12)<<setup;
    if (measured_search) out<<'\t'<<ready_kib;
    if (frontier_stats) out<<'\t'<<frontier_stats->jumps<<'\t'<<frontier_stats->probes<<'\t'<<frontier_stats->enqueued<<'\t'<<frontier_stats->fallbacks;
    out<<'\n';
}
int main(int argc,char** argv) {
    if (argc!=9 && argc!=11) throw std::runtime_error("hotspot phase method nodes edges workloads output config byte-cap [fixed-k pool]");
    const int fixed_k=argc==11?std::stoi(argv[9]):-1;
    const std::string pool=argc==11?argv[10]:"trace";
    if (pool!="degree" && pool!="trace") throw std::invalid_argument("unknown candidate pool");
    std::string phase=argv[1],method=argv[2];
    Graph g=Graph::load(std::stoul(argv[3]),argv[4]);
    Search search(g);
    fs::path work=argv[5],dest=argv[6];
    fs::create_directories(dest);
    bool measure=phase.rfind("measure-",0)==0;
    if (measure) phase.replace(0,8,"study-");
    if (phase=="study-fit" || phase=="study-build") {
        bool limited=measure && (method=="adaptive-demand-3" || method=="uniform-global-3");
        if (limited) method.resize(method.size()-2);
        bool frontier_budget=method=="frontier-budget";
        if (frontier_budget) method="adaptive-demand";
        bool uniform=method=="uniform-global";
        if(!uniform && method.rfind("adaptive-",0)!=0) throw std::runtime_error("invalid study method");
        auto policy=uniform?std::string("global"):method.substr(9);
        fit(g,search,work,dest,uniform?"uniform":"adaptive",std::stoull(argv[8]),fixed_k,pool,
            policy,phase=="study-build"?fs::path(argv[7]):fs::path{},true,limited,frontier_budget);
        return 0;
    }
    if (phase=="fit") {
        if (method!="profile" && method!="uniform" && method!="adaptive") throw std::runtime_error("unknown fit");
        fit(g,search,work,dest,method,std::stoull(argv[8]),fixed_k,pool);
        return 0;
    }
    bool study=phase=="study-eval" || phase=="study-transfer";
    if (phase!="eval" && !study) throw std::runtime_error("unknown phase");
    auto qs=load_queries(study?work:work/"benchmark.tsv",g.n,fixed_k);
    auto start=Clock::now();
    if (method=="bibfs") {
        evaluate(qs,dest,[&](const Query& q){return search.run(q);},0,0,study,phase=="study-transfer",measure?&search:nullptr);
    } else if (method=="tree") {
        CoverTree tree(g);
        double setup=seconds(start);
        Count bytes=sizeof(int)*tree.id.capacity()+sizeof(Node)*(tree.pre.capacity()+tree.post.capacity()+tree.depth.capacity());
        evaluate(qs,dest,[&](const Query& q){
            return tree.witness(g,q)?Answer{true,'U',0}:search.run(q);
        },bytes,setup);
    } else if (method=="uniform" || method=="adaptive" || method=="entry" || study) {
        std::vector<Node> roots; Config cfg;
        read_config(argv[7],g.n,roots,cfg);
        auto p=profiles(g,roots,cfg);
        if(method=="entry") {
            Index idx(p,roots,cfg);
            evaluate(qs,dest,[&](const Query& q){return idx.query(g,search,q);},idx.bytes(),seconds(start));
        } else {
            HotIndex idx(p,cfg,roots,g.n);
            if (measure) Profiles{}.swap(p);
            double setup=seconds(start);
            if(study) export_table(idx,dest/"table.bin");
            if (method=="frontier-budget" || method=="frontier-fixed" || method=="frontier-off") {
                FrontierSearch frontier(g,idx,search,method!="frontier-off");
                double frontier_setup=seconds(start);
                if (method!="frontier-off") {
                    std::ofstream out(dest/"table.bin",std::ios::binary|std::ios::app);
                    frontier.export_layers(out);
                }
                FrontierStats stats;
                bool replay=false;
                evaluate(qs,dest,[&](const Query& q){return frontier.query(q,replay?&stats:nullptr);},
                         idx.bytes()+frontier.extra_bytes(),frontier_setup,true,false,&search,nullptr,&stats,&replay);
                return 0;
            }
            evaluate(qs,dest,[&](const Query& q){return idx.query(search,q);},idx.bytes(),setup,study,phase=="study-transfer",
                     measure?&search:nullptr,measure?&idx:nullptr);
        }
    } else throw std::runtime_error("unknown method");
}
