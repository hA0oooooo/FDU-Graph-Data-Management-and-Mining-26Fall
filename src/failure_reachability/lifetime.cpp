#include "rank.hpp"
#include "../baselines/failure/es_tree.hpp"
#ifdef HAVE_REPLACEMENT
#include "../baselines/failure/replacement.hpp"
#endif
#include <chrono>
#include <filesystem>
#include <iostream>
#include <memory>
#include <random>
#include <tuple>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

#ifdef HAVE_ESTI
extern "C" size_t esti_fault_build(uint32_t nodes,uint32_t edges,
                                   const uint32_t* offsets_out,const uint32_t* neighbors_out,
                                   const uint32_t* offsets_in,const uint32_t* neighbors_in);
extern "C" bool esti_fault_may_reach(int s,int t,int k);
extern "C" size_t esti_fault_workspace();
#endif

namespace {
using namespace failure_reach;
using Clock = std::chrono::steady_clock;
using Ns = int64_t;
constexpr int default_batch_size = 256;

Ns ns_since(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

struct FaultBall {
    Node root = 0;
    Edge edge = 0;
    unsigned last_use = 0;
    std::vector<uint8_t> depth;
    std::vector<Node> visited;

    void fill(const Graph& g, const Query& q) {
        root = q.s;
        edge = q.failed;
        if (depth.empty()) depth.assign(g.n,unreachable);
        for (Node v : visited) depth[v] = unreachable;
        visited.assign(1,root);
        depth[root] = 0;
        const auto& adj = g.side[1];
        for (size_t i = 0; i < visited.size(); ++i) {
            Node u = visited[i];
            if (depth[u] == max_hops) break;
            for (auto e = adj.offsets[u]; e < adj.offsets[u+1]; ++e) {
                Node v = adj.neighbors[e];
                if (e == edge || depth[v] != unreachable) continue;
                depth[v] = depth[u]+1;
                visited.push_back(v);
            }
        }
    }
};

class FaultCache {
    std::array<FaultBall,12> entries;
    unsigned step = 0;
public:
    const FaultBall* find(const Query& query) {
        for (auto& row : entries) {
            if (row.last_use && row.root==query.s && row.edge==query.failed) {
                row.last_use=++step;
                return &row;
            }
        }
        return nullptr;
    }

    const FaultBall& get(const Graph& g,const Query& query) {
        FaultBall* least = &entries.front();
        for (auto& row : entries) {
            if (row.last_use && row.root == query.s && row.edge == query.failed) {
                row.last_use = ++step;
                return row;
            }
            if (row.last_use < least->last_use) least = &row;
        }
        least->fill(g,query);
        least->last_use = ++step;
        return *least;
    }
    void forget() {
        for (auto& row:entries) row.last_use=0;
    }

    size_t bytes() const {
        size_t sum = sizeof(*this);
        for (const auto& row : entries)
            sum += row.depth.capacity()+row.visited.capacity()*sizeof(Node);
        return sum;
    }
};

struct Batch {
    size_t source_slot;
    std::vector<Query> requests;
    std::vector<uint8_t> answers;
};

enum Profile { UNIFORM, WITNESS_PATH, SHARED, RECURRENT, INDEPENDENT };
const char* profile_names[] = {"uniform","witness-path","shared","recurrent","independent-path"};

bool shared_fault(Profile p) { return p == SHARED || p == RECURRENT; }

uint64_t mix(uint64_t x) {
    x = (x^(x>>30))*0xbf58476d1ce4e5b9ULL;
    x = (x^(x>>27))*0x94d049bb133111ebULL;
    return x^(x>>31);
}

// Preserve the BFS distances and pick an independently ranked equal-depth parent.
void independent_parents(Tree& tree, uint64_t seed) {
    const auto& in = tree.g.side[0];
    const auto& out = tree.g.side[1];
    for (Node v : tree.queue) {
        if (!tree.distance[v]) continue;
        Node best = tree.parent[v];
        for (auto i=in.offsets[v]; i<in.offsets[v+1]; ++i) {
            Node u = in.neighbors[i];
            if (tree.distance[u] >= 0 && tree.distance[u]+1 == tree.distance[v] &&
                mix((uint64_t(u)<<32 | v)^seed) < mix((uint64_t(best)<<32 | v)^seed)) best=u;
        }
        tree.parent[v]=best;
        auto begin = out.neighbors.begin();
        tree.link[v]=std::lower_bound(begin+out.offsets[best],begin+out.offsets[best+1],v)-begin;
    }
}

struct WorkloadStats {
    size_t flips=0, path_hits=0, positives=0, cross_checked=0, same_edge=0;
    std::array<size_t,3> hops{};
};

std::vector<Batch> workload(const Graph& g, const std::vector<Node>& sources, Profile profile,
                           int count, int batch_size, bool balanced, unsigned warm_seed, WorkloadStats& stats) {
    const auto& out = g.side[1];
    std::vector<Tree> trees;
    std::vector<std::vector<Node>> reachable;
    std::vector<Edge> frequent;
    std::vector<Tree> independent;
    unsigned seed = 2983 + (profile == INDEPENDENT ? WITNESS_PATH : profile) + warm_seed;
    std::mt19937 rng(seed);
    if (profile == INDEPENDENT) {
        for (Node source : sources) {
            auto& tree = independent.emplace_back(g,source,max_hops);
            independent_parents(tree,mix(seed+source+6173));
        }
    }
    for (Node source : sources) {
        trees.emplace_back(g,source,max_hops);
        const auto& tree = trees.back();
        reachable.emplace_back(tree.queue.begin()+1,tree.queue.end());
        const auto& r = reachable.back();
        frequent.push_back(r.empty() ? rng()%out.neighbors.size() : tree.link[r[rng()%r.size()]]);
    }
    std::vector<Batch> result;
    Search truth(g), forward(g);
    FaultBall one_failure;
    std::array<bool,3> checked_types{};
    std::vector<size_t> slots(sources.size());
    for (size_t i = 0; i < slots.size(); ++i) slots[i] = i;
    for (int b = 0; b < count; ++b) {
        size_t slot = rng()%sources.size();
        if (balanced) {
            if (b%slots.size()==0) std::shuffle(slots.begin(),slots.end(),rng);
            slot = slots[b%slots.size()];
        }
        const auto& tree = trees[slot];
        const auto& r = reachable[slot];
        Edge shared = profile == RECURRENT ? frequent[slot] :
            (r.empty() ? rng()%out.neighbors.size() : tree.link[r[rng()%r.size()]]);
        Batch batch{slot,{},{}};
        for (int i = 0; i < batch_size; ++i) {
            int k = 2+2*(rng()%3);
            Node target = rng()%g.n;
            Edge edge = rng()%out.neighbors.size();
            if ((profile == WITNESS_PATH || profile == INDEPENDENT) && !r.empty()) {
                target = r[rng()%r.size()];
                k = std::max(k,tree.distance[target]);
                // Preserve the chosen threshold set even when the witness is odd-length.
                k += k%2;
                unsigned layer = rng()%tree.distance[target];
                Node v = target;
                for (unsigned n=layer; n; --n) v=tree.parent[v];
                edge = tree.link[v];
                if (profile == INDEPENDENT) {
                    const auto& alternate = independent[slot];
                    v = target;
                    for (unsigned n=layer; n; --n) v=alternate.parent[v];
                    stats.same_edge += edge==alternate.link[v];
                    edge=alternate.link[v];
                }
            }
            if (shared_fault(profile)) {
                edge = shared;
                if (!r.empty() && i%2 == 0) target = r[rng()%r.size()];
            }
            Node u = Node(std::upper_bound(out.offsets.begin(),out.offsets.end(),edge)-out.offsets.begin()-1);
            const Query q{sources[slot],target,k,u,out.neighbors[edge],edge};
            batch.requests.push_back(q);
        }
        if (shared_fault(profile)) one_failure.fill(g,batch.requests.front());
        for (size_t i=0; i<batch.requests.size(); ++i) {
            const auto& q = batch.requests[i];
            bool value = shared_fault(profile) ? one_failure.depth[q.t]<=q.k : truth.run(q,true);
            bool before = tree.distance[q.t]>=0 && tree.distance[q.t]<=q.k;
            unsigned kind = !before ? 0 : value ? 1 : 2;
            if (i==0 || !checked_types[kind]) {
                if (forward.run(q,false)!=value) throw std::runtime_error("forward truth mismatch");
                ++stats.cross_checked;
                checked_types[kind]=true;
            }
            stats.positives += before;
            stats.flips += before && !value;
            stats.path_hits += before && !tree.witness_survives(q.t,q.failed);
            ++stats.hops[q.k/2-1];
            batch.answers.push_back(value);
        }
        result.push_back(std::move(batch));
    }
    return result;
}

struct MemoEntry {
    Node s = 0, t = 0;
    Edge e = 0;
    int k = -1;
    bool answer = false;
};

size_t memo_slot(const Query& q,size_t mask) {
    uint64_t h = (uint64_t(q.s)<<32)|q.t;
    h ^= (uint64_t(q.failed)*0x9e3779b97f4a7c15ULL) ^ (uint64_t(q.k)<<57);
    h = (h^(h>>30))*0xbf58476d1ce4e5b9ULL;
    h = (h^(h>>27))*0x94d049bb133111ebULL;
    return (h^(h>>31))&mask;
}

enum Method { BFS, BIBFS, WITNESS, DOUBLE, CACHE, DENSE, RANK, MEMO, DIRECT, ES, REPAIR, SWEEP
#ifdef HAVE_ESTI
  , ESTI_FILTER
#endif
#ifdef HAVE_REPLACEMENT
  , SEPARATOR_SSRP, NEAR_TAIL_DSO
#endif
};
const std::vector<std::string> methods = {
    "bfs","bibfs","witness","double-witness","cached-bfs","dense","rank","memoized-witness",
    "direct-rank","bounded-es","subtree-repair","sweep"
#ifdef HAVE_ESTI
    ,"esti-filter"
#endif
#ifdef HAVE_REPLACEMENT
    ,"ssrp-separator","dso-near-tail"
#endif
};

size_t tree_bytes(const Tree& row) {
    return row.distance.capacity()*sizeof(int)+row.link.capacity()*sizeof(Edge)
        +(row.parent.capacity()+row.queue.capacity())*sizeof(Node)+row.alternate.capacity();
}

void measure(const Graph& g,const std::vector<Node>& src,const std::vector<Batch>& input,
             const std::vector<Batch>& warm, Method method,int round,int k,
             const std::filesystem::path& path) {
    auto ready=Clock::now();
    std::vector<Tree> witnesses, second;
    std::vector<CompactTable> dense;
    std::vector<RankRow> rank;
    std::vector<fault_baseline::BoundedESTree> es;
#ifdef HAVE_REPLACEMENT
    std::vector<fault_baseline::ReplacementTable> replacement;
#endif
    std::unique_ptr<Search> point;
    bool search_work=method==BFS || method==BIBFS || method==WITNESS || method==DOUBLE || method==MEMO || method==CACHE;
#ifdef HAVE_ESTI
    search_work=search_work || method==ESTI_FILTER;
#endif
    bool use_cache=method==CACHE;
    if (search_work)
        point=std::make_unique<Search>(g);
    std::unique_ptr<FaultCache> cache;
    if (use_cache) cache=std::make_unique<FaultCache>();
    size_t bytes=0;
#ifdef HAVE_ESTI
    if (method==ESTI_FILTER) {
        const auto& out=g.side[1];
        const auto& in=g.side[0];
        bytes=esti_fault_build(g.n,out.neighbors.size(),out.offsets.data(),out.neighbors.data(),
                               in.offsets.data(),in.neighbors.data());
    }
#endif
    std::unique_ptr<RankBuilder> direct;
    if (method==DIRECT) direct=std::make_unique<RankBuilder>(g);
    for (Node s : src) {
        if (method==WITNESS || method==MEMO || method==DOUBLE
        ) {
            witnesses.emplace_back(g,s,max_hops);
            if (method==DOUBLE) second.emplace_back(g,s,max_hops,true);
        } else if (method==DENSE) {
            dense.emplace_back(milestones(g,s,max_hops,true));
        } else if (method==RANK || method==SWEEP) {
            rank.emplace_back(milestones(g,s,max_hops,method==RANK));
        } else if (method==REPAIR) {
            rank.emplace_back(repair<CompactTable>(g,Tree(g,s,max_hops),max_hops));
        } else if (method==DIRECT) {
            rank.emplace_back(direct->build(s,max_hops));
        } else if (method==ES) {
            es.emplace_back(g,s,max_hops);
#ifdef HAVE_REPLACEMENT
        } else if (method==SEPARATOR_SSRP) {
            replacement.push_back(fault_baseline::ShortSeparatorSSRP(g,s).build());
        } else if (method==NEAR_TAIL_DSO) {
            replacement.push_back(fault_baseline::NearTailDSO(g,s).build());
#endif
        }
    }
    direct.reset();
    std::vector<MemoEntry> memo(method==MEMO ? 16384 : 0);
    for (const auto& row : witnesses) bytes+=tree_bytes(row);
    for (const auto& row : second) bytes+=tree_bytes(row);
    for (const auto& row : dense) bytes+=row.rows.capacity()*sizeof(Milestones);
    for (const auto& row : rank) bytes+=row.bytes();
    for (const auto& row : es) bytes+=row.index_bytes();
#ifdef HAVE_REPLACEMENT
    bytes+=replacement.capacity()*sizeof(fault_baseline::ReplacementTable);
    for (const auto& row : replacement) bytes+=row.bytes();
#endif
    bytes+=(witnesses.capacity()+second.capacity())*sizeof(Tree)
        +dense.capacity()*sizeof(CompactTable)+rank.capacity()*sizeof(RankRow)
        +memo.capacity()*sizeof(MemoEntry)+es.capacity()*sizeof(fault_baseline::BoundedESTree);
    const Ns build=ns_since(ready);
    size_t answer_capacity=0;
    for (const auto& batch : input) answer_capacity=std::max(answer_capacity,batch.requests.size());
    for (const auto& batch : warm) answer_capacity=std::max(answer_capacity,batch.requests.size());
    std::vector<uint8_t> answers(answer_capacity);
    auto process=[&](const Batch& batch) {
        size_t slot=batch.source_slot;
        const FaultBall* ball=nullptr;
        for (size_t j=0;j<batch.requests.size();++j) {
            const auto& q=batch.requests[j];
            bool yes=false;
            switch (method) {
            case BFS: case BIBFS: yes=point->run(q,method==BIBFS); break;
            case DENSE: yes=dense[slot].allows(q.t,q.failed,q.k); break;
            case RANK: case DIRECT: case REPAIR: case SWEEP: yes=rank[slot].allows(q); break;
            case CACHE:
                if (!ball || ball->root!=q.s || ball->edge!=q.failed) {
                    ball=cache->find(q);
                    // A repeated adjacent key pays for a full ball; isolated misses use point search.
                    if (!ball && j+1<batch.requests.size() && batch.requests[j+1].s==q.s &&
                        batch.requests[j+1].failed==q.failed) ball=&cache->get(g,q);
                }
                yes=ball ? ball->depth[q.t]<=q.k : point->run(q,true);
                break;
            case ES:
                es[slot].exclude(q.u,q.v,q.failed);
                yes=es[slot].distance(q.t)<=unsigned(q.k);
                break;
#ifdef HAVE_ESTI
            case ESTI_FILTER:
                yes=esti_fault_may_reach(q.s,q.t,q.k) && point->run(q,true);
                break;
#endif
#ifdef HAVE_REPLACEMENT
            case SEPARATOR_SSRP: case NEAR_TAIL_DSO:
                yes=replacement[slot].allows(q);
                break;
#endif
            case WITNESS: case DOUBLE: case MEMO: {
                MemoEntry* entry=method==MEMO ? &memo[memo_slot(q,memo.size()-1)] : nullptr;
                if (entry && entry->s==q.s && entry->t==q.t && entry->e==q.failed && entry->k==q.k) {
                    yes=entry->answer;
                } else {
                    const auto& tree=witnesses[slot];
                    yes=tree.distance[q.t]>=0 && tree.distance[q.t]<=q.k &&
                        (tree.witness_survives(q.t,q.failed) ||
                         (method==DOUBLE && second[slot].witness_survives(q.t,q.failed)) ||
                         point->run(q,true));
                    if (entry) *entry={q.s,q.t,q.failed,q.k,yes};
                }
                break;
            }
            }
            answers[j]=yes;
        }
    };
    auto verify=[&](const Batch& b) {
        if (!std::equal(b.answers.begin(),b.answers.end(),answers.begin()))
            throw std::runtime_error("method disagrees with delete-and-search oracle");
    };
    auto index_bytes=[&]() { return bytes+(cache ? cache->bytes() : 0); };
    auto workspace=[&]() {
        size_t work=point ? point->bytes() : 0;
        for (const auto& row : es) work+=row.work_bytes();
#ifdef HAVE_ESTI
        if (method==ESTI_FILTER) work+=esti_fault_workspace();
#endif
        return work+answers.capacity()*sizeof(uint8_t);
    };
    const bool hot=!warm.empty();
    for (const auto& batch : warm) { process(batch); verify(batch); }
    std::vector<Ns> times;
    std::vector<std::array<uint64_t,5>> prefixes;
    Ns total=0;
    size_t queries=0;
    for (size_t i=0;i<input.size();++i) {
        const auto& batch=input[i];
        auto begin=Clock::now();
        process(batch);
        Ns elapsed=ns_since(begin);
        verify(batch);
        queries+=batch.requests.size();
        total+=elapsed;
        times.push_back(elapsed);
        if (!hot && (i+1==8 || i+1==64 || i+1==input.size())) {
            prefixes.push_back({i+1,uint64_t(total),index_bytes(),workspace(),queries});
        }
    }
    struct rusage peak {};
    getrusage(RUSAGE_SELF,&peak);
    std::ofstream file(path,std::ios::app);
    for (const auto& row : prefixes)
        file<<round<<'\t'<<row[0]<<'\t'<<build<<'\t'<<row[1]<<'\t'<<row[2]<<'\t'
            <<row[3]<<'\t'<<peak.ru_maxrss<<'\t'<<row[4]<<'\n';
    if (hot) {
        auto sorted=times;
        std::sort(sorted.begin(),sorted.end());
        file<<round<<'\t'<<k<<'\t'<<total<<'\t'<<queries<<'\t'<<sorted[(sorted.size()-1)/2]
            <<'\t'<<sorted[(95*sorted.size()+99)/100-1]<<'\t'<<index_bytes()<<'\t'<<workspace()
            <<'\t'<<peak.ru_maxrss<<'\n';
    } else {
        std::ofstream sequence(path.string()+".prefix",std::ios::app);
        Ns prefix=build;
        sequence<<round;
        for (Ns elapsed : times) { prefix+=elapsed; sequence<<'\t'<<prefix; }
        sequence<<'\n';
        if (!sequence) throw std::runtime_error("could not write query prefixes");
    }
    if (!file) throw std::runtime_error("could not write timings");
}

std::vector<Batch> threshold(const std::vector<Batch>& input,int k) {
    std::vector<Batch> result;
    for (const auto& batch : input) {
        Batch picked{batch.source_slot,{},{}};
        for (size_t i=0;i<batch.requests.size();++i) {
            if (batch.requests[i].k!=k) continue;
            picked.requests.push_back(batch.requests[i]);
            picked.answers.push_back(batch.answers[i]);
        }
        result.push_back(std::move(picked));
    }
    return result;
}

void run_child(const Graph& g,const std::vector<Node>& src,const std::vector<Batch>& input,
               const std::vector<Batch>& warm,Method m,int repeat,int k,
               const std::filesystem::path& path,std::ofstream& status) {
    pid_t child=fork();
    if (child<0) throw std::runtime_error("could not start measurement");
    if (!child) {
        try {
            measure(g,src,input,warm,m,repeat,k,path);
            _exit(0);
        } catch (const std::bad_alloc&) {
            _exit(42);
        } catch (const std::exception& error) {
            std::cerr<<methods[m]<<": "<<error.what()<<'\n';
            _exit(1);
        }
    }
    int result=0;
    if (waitpid(child,&result,0)<0) throw std::runtime_error("could not collect measurement");
    if (result)
        status<<methods[m]<<'\t'<<repeat<<'\t'<<k<<'\t'<<(warm.empty() ? "cold" : "hot")<<'\t'
              <<(WIFEXITED(result) && WEXITSTATUS(result)==42 ? "allocation-failed" : "execution-failed")<<'\t'
              <<(WIFEXITED(result) ? WEXITSTATUS(result) : -WTERMSIG(result))<<'\n'<<std::flush;
}

void fingerprint_input(const std::filesystem::path& path, const std::vector<Batch>& input) {
    std::ofstream requests(path.string()+".requests"), answers(path.string()+".answers",std::ios::binary);
    for (const auto& batch : input) {
        for (size_t i=0;i<batch.requests.size();++i) {
            const auto& q=batch.requests[i];
            requests<<q.s<<'\t'<<q.t<<'\t'<<q.k<<'\t'<<q.failed<<'\t'<<q.u<<'\t'<<q.v<<'\n';
            answers.put(batch.answers[i]);
        }
    }
    if (!requests || !answers) throw std::runtime_error("could not fingerprint frozen stream");
}

}

int main(int argc,char** argv) {
    if (argc!=10 && argc!=11)
        throw std::runtime_error("lifetime N EDGES SOURCES OUTPUT PROFILE BATCHES REPEATS FIXED METHODS [BALANCED_BATCH_SIZE]");
    auto load=Clock::now();
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    auto load_ns=ns_since(load);
    std::ifstream selected(argv[3]);
    std::vector<Node> sources;
    for (Node s;selected>>s;) sources.push_back(s);
    auto out=std::filesystem::path(argv[4]);
    std::string profile_name=argv[5];
    int count=std::stoi(argv[6]), repeats=std::stoi(argv[7]);
    const bool compact=argc==11;
    const int batch_size=compact ? std::stoi(argv[10]) : default_batch_size;
    if (sources.empty() || count<=0 || batch_size<=0 || (compact && count%int(sources.size())!=0))
        throw std::runtime_error("balanced batches must cover each source equally");
    const bool fixed=std::stoi(argv[8]);
    std::string filter=","+std::string(argv[9])+",";
    std::vector<Method> pool;
    for (size_t m=0;m<methods.size();++m)
        if (filter==",all," || filter.find(","+methods[m]+",")!=std::string::npos)
            pool.push_back(Method(m));
    if (pool.empty()) throw std::runtime_error("no available measurement method");
    for (int p=UNIFORM;p<=INDEPENDENT;++p) {
        if (profile_name!="all" && profile_name!=profile_names[p]) continue;
        auto profile=out/profile_names[p];
        std::filesystem::create_directories(profile);
        WorkloadStats stat, warm_stat;
        auto input=workload(g,sources,Profile(p),count,batch_size,compact,0,stat);
        auto warm=workload(g,sources,Profile(p),compact ? count : 8,batch_size,compact,15000,warm_stat);
        fingerprint_input(profile/"cold",input);
        fingerprint_input(profile/"warm",warm);
        std::vector<std::tuple<Node,Node,Edge,int>> keys;
        std::vector<std::pair<Node,Edge>> fault_keys;
        for (const auto& batch : input)
            for (const auto& q : batch.requests) {
                keys.emplace_back(q.s,q.t,q.failed,q.k);
                fault_keys.emplace_back(q.s,q.failed);
            }
        std::sort(keys.begin(),keys.end());
        std::sort(fault_keys.begin(),fault_keys.end());
        keys.erase(std::unique(keys.begin(),keys.end()),keys.end());
        fault_keys.erase(std::unique(fault_keys.begin(),fault_keys.end()),fault_keys.end());
        std::ofstream stats(profile/"workload.tsv");
        stats<<"requests\tunique_requests\tunique_fault_keys\twitness_hits\tbefore_positive\tanswer_flips\t"
              <<"k2\tk4\tk6\tforward_checked\tmatching_original_edge\tgraph_load_ns\n"
             <<count*batch_size<<'\t'<<keys.size()<<'\t'<<fault_keys.size()<<'\t'<<stat.path_hits<<'\t'
             <<stat.positives<<'\t'<<stat.flips<<'\t'<<stat.hops[0]<<'\t'<<stat.hops[1]<<'\t'<<stat.hops[2]
             <<'\t'<<stat.cross_checked<<'\t'<<stat.same_edge<<'\t'<<load_ns<<'\n';
        std::ofstream status(profile/"failures.tsv");
        status<<"method\trepeat\tk\tphase\tstatus\texit\n";
        status.flush();
        for (int r=0;r<repeats;++r) {
            for (size_t j=0;j<pool.size();++j) {
                auto m=pool[(r+j)%pool.size()];
                auto basename=profile/methods[m];
                run_child(g,sources,input,{},m,r,0,basename.string()+".cold",status);
                run_child(g,sources,input,warm,m,r,0,basename.string()+".hot",status);
                if (fixed) {
                    for (int k : {2,4,6})
                        run_child(g,sources,threshold(input,k),threshold(warm,k),m,r,k,
                                  basename.string()+".hot",status);
                }
            }
        }
    }
}
