#pragma once
#include <optional>

namespace joint {
struct Exhausted {};
struct Work {
    Count limit, used=0;
    void reserve(Count row) const { if (row>limit-used) throw Exhausted{}; }
    void charge(Count row) { reserve(row); used+=row; }
};

template<class Trace>
struct Traced {
    Trace& trace;
    Work& work;
    const HotIndex* index;
    int decide(Node u,int dir,int j,int r,Node target) const {
        return index?index->decide(u,dir,j,r,target):0;
    }
    void scanned(Node u,int dir,int j,int r,Count n) {
        work.charge(n);
        trace.scanned(u,dir,j,r,n);
    }
};

template<class Trace>
Answer query(Search& search,const Query& q,Trace& trace,Work& work,const HotIndex* index=nullptr) {
    Traced<Trace> policy{trace,work,index};
    return search.observe_layers(q,policy,true,[](int,int,int,size_t){},
                                 [&](Count row){work.reserve(row);});
}

struct Action {
    size_t dir;
    int radius;
    Count gain,bytes;
    double score;
};

inline std::vector<Action> actions(const Graph& graph,const Profiles& p,const Histogram& hist,
                                   Config& cfg,const Config& limits,int uniform,Count cap) {
    std::vector<Action> result;
    Count current=HotIndex::estimate(p,cfg,graph.n);
    for (size_t i=0;i<cfg.size();++i) {
        int old=cfg[i];
        Count gain=0;
        for (int h=old+1;h<=limits[i];++h) {
            gain+=hist.scans[i][h];
            if (!gain || (uniform && h!=uniform)) continue;
            cfg[i]=h;
            Count bytes=HotIndex::estimate(p,cfg,graph.n);
            cfg[i]=old;
            if (bytes<=cap)
                result.push_back({i,h,gain,bytes,double(gain)/std::max<Count>(1,bytes>current?bytes-current:0)});
        }
    }
    std::stable_sort(result.begin(),result.end(),[](const Action& a,const Action& b) {
        if (a.score!=b.score) return a.score>b.score;
        return std::tie(a.bytes,a.dir,a.radius)<std::tie(b.bytes,b.dir,b.radius);
    });
    return result;
}

inline Count proxy(const Histogram& hist,const Config& cfg) {
    Count gain=0;
    for (size_t i=0;i<cfg.size();++i)
        for (int h=1;h<=cfg[i];++h) gain+=hist.scans[i][h];
    return gain;
}

inline void fit(const Graph& graph,Search& search,const fs::path& input,const fs::path& dest,
                const std::string& method,Count cap,Count work_cap,bool diagnose) {
    auto train=load_queries(input/"train.tsv",graph.n,-1);
    auto val=load_queries(input/"validation.tsv",graph.n,-1);
    Work work{work_cap};
    Work diagnostic{std::numeric_limits<Count>::max()};
    Count discovery=0,training_scans=0,probe=0,replay=0,validation=0;
    double discovery_s=0,training_s=0,probe_s=0,choose_s=0,replay_s=0,validation_s=0;
    double diagnostic_s=0;
    std::string phase="discovery",stop="completed";
    std::vector<Node> roots;
    Config limits,chosen;
    Profiles profiles;
    std::vector<Config> configs;
    size_t accepted=0;
    int uniform=0;
    std::ostringstream steps,diagnostics,validation_rows;
    steps<<"round\troot\tdirection\taction\told_h\tnew_h\tbytes_before\tbytes_after\tpredicted_scans\treplay_before\treplay_after\tactual_saved\twork_after\n";
    diagnostics<<"round\trank\troot\tdirection\told_h\tnew_h\tpredicted_scans\tactual_saved\tdiagnostic_scans\n";
    validation_rows<<"candidate\tencode_s\tvalidation_cost_s\tbytes\tscans\n";
    auto start=Clock::now(),tick=start;
    Count phase_work=0;
    auto begin=[&](const std::string& name){phase=name; tick=Clock::now(); phase_work=work.used;};
    auto finish=[&]() {
        double elapsed=seconds(tick);
        Count delta=work.used-phase_work;
        if (phase=="discovery") {discovery+=delta; discovery_s+=elapsed;}
        if (phase=="training") {training_scans+=delta; training_s+=elapsed;}
        if (phase=="probe") {probe+=delta; probe_s+=elapsed;}
        if (phase=="replay") {replay+=delta; replay_s+=elapsed;}
        if (phase=="choose") choose_s+=elapsed;
        if (phase=="validation") {validation+=delta; validation_s+=elapsed;}
    };
    try {
        RootTrace trace(graph.n);
        for (const auto& q:train) check(q,query(search,q,trace,work));
        roots=ranked_roots(trace,method=="adaptive-demand"?12:48);
        finish();
        chosen.resize(2*roots.size());
        limits.resize(chosen.size());
        profiles.resize(chosen.size());
        configs.push_back(chosen);
        auto collect=[&](Histogram& hist,const HotIndex* index) {
            for (const auto& q:train) {
                hist.source=q.s;
                check(q,query(search,q,hist,work,index));
            }
        };
        begin("training");
        std::optional<Histogram> stats;
        stats.emplace(roots);
        collect(*stats,nullptr);
        limits=probe_limits(*stats,"demand",6);
        finish();
        begin("probe");
        for (size_t i=0;i<limits.size();++i) if (limits[i])
            profiles[i]=explore(graph.side[i%2],roots[i/2],limits[i],[&](Count row){work.charge(row);});
        finish();
        begin("choose");
        if (method=="adaptive-demand" || method=="wide-static") {
            configs=proposals(graph,profiles,*stats,0,cap,limits,
                [&](const Config& cfg,size_t dir,int depth,Count gain,Count before,Count after) {
                    const char* kind=cfg[dir]?"expand":cfg[dir^1]?"direction":"root";
                    steps<<++accepted<<'\t'<<roots[dir/2]<<'\t'<<dir%2<<'\t'<<kind<<'\t'<<cfg[dir]<<'\t'
                         <<depth<<'\t'<<before<<'\t'<<after<<'\t'<<gain<<'\t'
                         <<stats->total<<"\tNA\tNA\t"<<work.used<<'\n';
                });
            finish();
        } else {
            if (method=="wide-fixed") {
                Count best=0;
                for (int h=1;h<6;++h) {
                    auto trial=proposals(graph,profiles,*stats,h,cap,limits);
                    if (Count gain=proxy(*stats,trial.back()); gain>best) {best=gain; uniform=h;}
                }
            }
            Config current=chosen;
            finish();
            for (size_t round=1;round<=12;++round) {
                begin("choose");
                auto ranked=actions(graph,profiles,*stats,current,limits,uniform,cap);
                if (ranked.empty()) {finish(); stop="no_action"; break;}
                const auto action=ranked.front();
                const size_t dir=action.dir;
                int old=current[dir];
                const char* kind=old?"expand":current[dir^1]?"direction":"root";
                Count old_bytes=HotIndex::estimate(profiles,current,graph.n);
                Count before=stats->total;
                if (diagnose && round<=3) {
                    auto clock=Clock::now();
                    for (size_t rank=0;rank<std::min<size_t>(3,ranked.size());++rank) {
                        const auto alt=ranked[rank];
                        Config trial=current;
                        trial[alt.dir]=alt.radius;
                        HotIndex index(profiles,trial,roots,graph.n);
                        PlainSearch trace;
                        Count initial=diagnostic.used;
                        for (const auto& q:train) check(q,query(search,q,trace,diagnostic,&index));
                        Count scans=diagnostic.used-initial;
                        diagnostics<<round<<'\t'<<rank+1<<'\t'<<roots[alt.dir/2]<<'\t'<<alt.dir%2<<'\t'
                                   <<current[alt.dir]<<'\t'<<alt.radius<<'\t'<<alt.gain<<'\t'
                                   <<int64_t(before)-int64_t(scans)<<'\t'<<scans<<'\n';
                    }
                    diagnostic_s+=seconds(clock);
                }
                current[dir]=action.radius;
                finish();
                ++accepted;
                begin("replay");
                std::optional<Count> after;
                try {
                    HotIndex index(profiles,current,roots,graph.n);
                    stats.emplace(roots);
                    collect(*stats,&index);
                    after=stats->total;
                } catch (const Exhausted&) {
                    stop="replay_budget";
                }
                finish();
                steps<<round<<'\t'<<roots[dir/2]<<'\t'<<dir%2<<'\t'<<kind<<'\t'<<old<<'\t'<<action.radius<<'\t'
                     <<old_bytes<<'\t'<<action.bytes<<'\t'<<action.gain<<'\t'<<before<<'\t'
                     <<(after?std::to_string(*after):"NA")<<'\t'
                     <<(after?std::to_string(int64_t(before)-int64_t(*after)):"NA")<<'\t'<<work.used<<'\n';
                if (configs.size()==1) configs.push_back(current);
                if (!after || round==12) {
                    if (configs.back()!=current) configs.push_back(current);
                    if (after) stop="action_limit";
                    break;
                }
                if (round<12) {
                    if (configs.size()==2 && configs.back()!=current) configs.push_back(current);
                    else if (configs.size()==3) configs.back()=current;
                }
            }
        }
        chosen=configs.back();
        begin("validation");
        double best=std::numeric_limits<double>::infinity();
        Count best_bytes=0;
        for (size_t i=0;i<configs.size();++i) {
            auto t=Clock::now();
            HotIndex index(profiles,configs[i],roots,graph.n);
            double encoding=seconds(t);
            Count before=work.used;
            PlainSearch trace;
            auto timing=khop_bench::measure(val.size(),[&](size_t j){
                auto answer=query(search,val[j],trace,work,&index);
                return answer.yes;
            });
            for (size_t j=0;j<val.size();++j) check(val[j],{bool(timing.answers[j]),'F',0});
            double score=encoding+1e-3*double(timing.median_ns)/val.size();
            validation_rows<<i<<'\t'<<encoding<<'\t'<<score<<'\t'<<index.bytes()<<'\t'<<work.used-before<<'\n';
            if (score<best || (score==best && index.bytes()<best_bytes)) {
                best=score;
                best_bytes=index.bytes();
                chosen=configs[i];
            }
        }
        finish();
    } catch (const Exhausted&) {
        stop=phase+"_budget";
        finish();
    }
    tick=Clock::now();
    HotIndex final(profiles,chosen,roots,graph.n);
    double encode_s=seconds(tick);
    double build_s=seconds(start)-diagnostic_s;
    if (work.used!=discovery+training_scans+probe+replay+validation || final.bytes()>cap)
        throw std::logic_error("joint budget accounting");
    export_table(final,dest/"table.bin");
    std::ofstream cfg(dest/"radii.tsv");
    cfg<<"root\tin\tout\n";
    size_t active=0,directions=0;
    for (size_t i=0;i<roots.size();++i) {
        cfg<<roots[i]<<'\t'<<chosen[2*i]<<'\t'<<chosen[2*i+1]<<'\n';
        active+=bool(chosen[2*i] || chosen[2*i+1]);
        directions+=bool(chosen[2*i])+bool(chosen[2*i+1]);
    }
    std::ofstream out(dest/"fit.tsv");
    out<<"build_s\tindex_bytes\tcandidates\tdiscovery_s\ttraining_s\tprobe_s\tchoose_s\treplay_s\tvalidation_s\tencode_s\t"
         "discovery_scans\ttraining_scans\tprobe_scans\treplay_scans\tvalidation_scans\twork_scans\t"
         "pool_roots\tactive_roots\tactive_directions\taccepted_actions\tcommon_radius\tdiagnostic_scans\tstop\n"
       <<std::setprecision(12)<<build_s<<'\t'<<final.bytes()<<'\t'<<configs.size()<<'\t'<<discovery_s<<'\t'<<training_s<<'\t'
       <<probe_s<<'\t'<<choose_s<<'\t'<<replay_s<<'\t'<<validation_s<<'\t'<<encode_s<<'\t'<<discovery<<'\t'
       <<training_scans<<'\t'<<probe<<'\t'<<replay<<'\t'<<validation<<'\t'<<work.used<<'\t'<<roots.size()<<'\t'
       <<active<<'\t'<<directions<<'\t'<<accepted<<'\t'<<uniform<<'\t'<<diagnostic.used<<'\t'<<stop<<'\n';
    std::ofstream(dest/"actions.tsv")<<steps.str();
    std::ofstream(dest/"diagnostics.tsv")<<diagnostics.str();
    std::ofstream(dest/"validation.tsv")<<validation_rows.str();
    std::ofstream candidates(dest/"candidates.tsv");
    candidates<<"candidate\tradii\n";
    for (size_t i=0;i<configs.size();++i) {
        candidates<<i<<'\t';
        for (int radius:configs[i]) candidates<<radius<<' ';
        candidates<<'\n';
    }
}
}
