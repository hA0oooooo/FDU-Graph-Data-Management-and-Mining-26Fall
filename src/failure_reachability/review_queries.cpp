#include "rank.hpp"
#include <filesystem>
#include <iostream>
#include <memory>
#include <random>
#include <set>
#include <tuple>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using Clock = std::chrono::steady_clock;
constexpr Edge healthy = std::numeric_limits<Edge>::max();

int64_t since(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

struct Ball {
    std::vector<uint8_t> depth;
    std::vector<Node> reached;
    explicit Ball(Node n=0):depth(n,unreachable) {}
    void fill(const Graph& g,Node s,int cap,Edge failed,std::vector<Edge>* parents=nullptr) {
        if (depth.empty()) depth.assign(g.n,unreachable);
        for (Node u : reached) depth[u]=unreachable;
        reached.assign(1,s);
        depth[s]=0;
        const auto& out=g.side[1];
        for (size_t i=0;i<reached.size();++i) {
            Node u=reached[i];
            if (depth[u]==cap) break;
            for (Edge e=out.offsets[u]; e<out.offsets[u+1]; ++e) {
                Node v=out.neighbors[e];
                if (e==failed || depth[v]!=unreachable) continue;
                depth[v]=depth[u]+1;
                if (parents) (*parents)[v]=e;
                reached.push_back(v);
            }
        }
    }
    size_t bytes() const {
        return depth.capacity()*sizeof(uint8_t)+reached.capacity()*sizeof(Node);
    }
};

struct Request { Query q; int before,after; };
using Requests=std::vector<Request>;

void save(const std::filesystem::path& path,const Requests& requests) {
    std::ofstream out(path);
    out<<"source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted\n";
    for (const auto& [q,before,after] : requests)
        out<<q.s<<'\t'<<q.t<<'\t'<<q.k<<'\t'<<q.failed<<'\t'<<q.u<<'\t'<<q.v
           <<'\t'<<before<<'\t'<<after<<'\n';
    if (!out) throw std::runtime_error("could not save workload");
}

Requests load(const std::filesystem::path& path) {
    std::ifstream in(path);
    std::string header;
    std::getline(in,header);
    Requests result;
    Request row;
    auto& q=row.q;
    while (in>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>row.before>>row.after)
        result.push_back(row);
    if (!in.eof() || result.empty()) throw std::runtime_error("invalid or empty frozen workload");
    return result;
}

void generate(const Graph& g,const std::vector<Node>& sources,int cap,unsigned seed,
              const std::filesystem::path& dir,int natural_per_source) {
    std::mt19937 rng(seed);
    Ball original(g.n), deleted(g.n);
    std::vector<Edge> parents(g.n);
    const auto& out=g.side[1];
    auto from=[&](Edge edge) -> Node {
        return std::upper_bound(out.offsets.begin(),out.offsets.end(),edge)-out.offsets.begin()-1;
    };
    Requests natural, tied_base, tied_flip, frequent;
    std::ofstream pools(dir/"pools.tsv");
    pools<<"source\treachable\tattempted\tpaired_unique\trepeat_key\tflip_at_probe\n";
    for (Node s : sources) {
        original.fill(g,s,cap,healthy,&parents);
        std::array<std::vector<Node>,max_hops+1> by_k;
        for (Node t : original.reached) {
            if (s==t) continue;
            for (int k=original.depth[t]; k<=cap; ++k) by_k[k].push_back(t);
        }
        auto request=[&](Node t,int k,Edge e) {
            return Request{{s,t,k,from(e),out.neighbors[e],e},original.depth[t],deleted.depth[t]};
        };
        for (int i=0;i<natural_per_source;++i) {
            const Node t=std::uniform_int_distribution<Node>(0,g.n-1)(rng);
            const Edge e=std::uniform_int_distribution<Edge>(0,out.neighbors.size()-1)(rng);
            deleted.fill(g,s,cap,e);
            natural.push_back(request(t,2*(1+i%(cap/2)),e));
        }
        if (natural_per_source>80) continue;
        Edge frequent_edge=healthy;
        Node probe=s;
        std::set<std::tuple<Node,int,Edge>> seen;
        int attempts=0;
        for (int i=0;i<240 && seen.size()<96;++i) {
            const int k=2*(1+i%(cap/2));
            if (by_k[k].empty()) continue;
            ++attempts;
            const Node t=by_k[k][rng()%by_k[k].size()];
            Node u=t;
            for (unsigned hops=rng()%original.depth[t]; hops; --hops) u=from(parents[u]);
            const Edge e=parents[u];
            deleted.fill(g,s,cap,e);
            if (deleted.depth[t]<=k || !seen.emplace(t,k,e).second) continue;
            tied_flip.push_back(request(t,k,e));
            if (frequent_edge==healthy) {
                frequent_edge=e;
                probe=t;
            }
            const Edge first=std::uniform_int_distribution<Edge>(0,out.neighbors.size()-1)(rng);
            deleted.fill(g,s,cap,first);
            // At most k edges can be on the original short witness.
            if (deleted.depth[t]>k) {
                bool found=false;
                for (int j=1;j<=cap;++j) {
                    const Edge other=(uint64_t(first)+j)%out.neighbors.size();
                    deleted.fill(g,s,cap,other);
                    if (deleted.depth[t]<=k) {
                        tied_base.push_back(request(t,k,other));
                        found=true;
                        break;
                    }
                }
                if (!found) throw std::runtime_error("no surviving original witness found");
            } else tied_base.push_back(request(t,k,first));
        }
        bool flips=frequent_edge!=healthy;
        if (!flips) frequent_edge=std::uniform_int_distribution<Edge>(0,out.neighbors.size()-1)(rng);
        deleted.fill(g,s,cap,frequent_edge);
        for (int i=0;i<80;++i) {
            const int k=2*(1+i%(cap/2));
            const Node t=flips && i%4==0 ? probe : by_k[k].empty() ?
                std::uniform_int_distribution<Node>(0,g.n-1)(rng) :
                by_k[k][rng()%by_k[k].size()];
            frequent.push_back(request(t,k,frequent_edge));
        }
        pools<<s<<'\t'<<original.reached.size()<<'\t'<<attempts<<'\t'<<seen.size()<<'\t'
             <<frequent_edge<<'\t'<<flips<<'\n';
    }
    std::mt19937 order(seed+1717);
    std::shuffle(natural.begin(),natural.end(),order);
    std::shuffle(frequent.begin(),frequent.end(),order);
    save(dir/"natural.tsv",natural);
    if (natural_per_source>80) return;
    save(dir/"repeated.tsv",frequent);
    std::vector<size_t> pairs(tied_flip.size());
    std::iota(pairs.begin(),pairs.end(),0);
    std::shuffle(pairs.begin(),pairs.end(),order);
    if (pairs.empty()) return;
    const size_t count=std::min<size_t>(1000,pairs.size());
    for (int rate : {0,25,50}) {
        Requests requests;
        requests.reserve(count);
        for (size_t i=0;i<count;++i) {
            const size_t item=pairs[i];
            requests.push_back(i%4<static_cast<size_t>(rate/25) ? tied_flip[item] : tied_base[item]);
        }
        save(dir/("flip-"+std::to_string(rate)+".tsv"),requests);
    }
}

class Cache {
    struct Entry {
        uint64_t key=0;
        size_t use=0;
        Ball ball;
    };
    std::array<Entry,12> entries;
    size_t clock=0;
public:
    const Ball* lookup(const Graph& g,const Query& q,int cap) {
        const uint64_t key=(uint64_t(q.s)<<32)|q.failed;
        Entry* least=&entries.front();
        for (auto& entry : entries) {
            if (entry.use && entry.key==key) {
                entry.use=++clock;
                return &entry.ball;
            }
            if (entry.use<least->use) least=&entry;
        }
        least->key=key;
        least->use=++clock;
        least->ball.fill(g,q.s,cap,q.failed);
        return &least->ball;
    }

    size_t bytes() const {
        size_t total=sizeof(*this);
        for (const auto& entry : entries) total+=entry.ball.bytes();
        return total;
    }
};

void measure(const Graph& g,const std::vector<Node>& sources,int cap,
             const Requests& requests,const Requests& warm,int method,int round,int count,
             const std::filesystem::path& path) {
    const auto start=Clock::now();
    std::vector<RankRow> rows;
    std::vector<Node> sorted;
    std::unique_ptr<Search> search;
    std::unique_ptr<Cache> cache;
    if (method<=1) {
        sorted=sources;
        std::sort(sorted.begin(),sorted.end());
        rows.reserve(sorted.size());
        RankBuilder builder(g);
        for (Node source : sorted) rows.push_back(builder.build(source,cap));
    } else if (method==2) search=std::make_unique<Search>(g);
    else if (method==3) cache=std::make_unique<Cache>();
    const auto build=since(start);
    size_t bytes=rows.capacity()*sizeof(RankRow)+sorted.capacity()*sizeof(Node);
    for (const auto& row : rows) bytes+=row.bytes();
    size_t workspace=0;
    std::vector<uint8_t> answers(count);
    std::vector<size_t> slots;
    if (method==1) {
        slots.reserve(count);
        for (int i=0;i<count;++i)
            slots.push_back(std::lower_bound(sorted.begin(),sorted.end(),requests[i].q.s)-sorted.begin());
    }
    if (!warm.empty()) {
        for (const auto& record : warm) {
            const auto& q=record.q;
            bool yes=false;
            if (method<=1) {
                const auto i=std::lower_bound(sorted.begin(),sorted.end(),q.s)-sorted.begin();
                yes=rows[i].allows(q);
            } else if (method==2) yes=search->run(q,true);
            else if (method==3) yes=cache->lookup(g,q,cap)->depth[q.t]<=q.k;
            if (yes!=(record.after<=q.k)) throw std::runtime_error("warm fault answer mismatch");
        }
    }

    const auto started=Clock::now();
    if (method==4) {
        std::vector<int> order(count);
        std::iota(order.begin(),order.end(),0);
        auto key=[&](int i) {
            const auto& q=requests[i].q;
            return std::pair(q.s,q.failed);
        };
        std::sort(order.begin(),order.end(),[&](int a,int b) { return key(a)<key(b); });
        Ball ball(g.n);
        std::pair<Node,Edge> current{g.n,healthy};
        for (int i : order) {
            const auto& q=requests[i].q;
            if (current!=key(i)) {
                current=key(i);
                ball.fill(g,q.s,cap,q.failed);
            }
            answers[i]=ball.depth[q.t]<=q.k;
        }
        workspace=order.capacity()*sizeof(int)+ball.bytes();
    } else {
        for (int i=0;i<count;++i) {
            const auto& q=requests[i].q;
            switch (method) {
                case 0: {
                    const auto source=std::lower_bound(sorted.begin(),sorted.end(),q.s)-sorted.begin();
                    answers[i]=rows[source].allows(q);
                    break;
                }
                case 1: answers[i]=rows[slots[i]].allows(q); break;
                case 2: answers[i]=search->run(q,true); break;
                case 3: answers[i]=cache->lookup(g,q,cap)->depth[q.t]<=q.k; break;
            }
        }
    }
    const auto query=since(started);
    if (search) workspace=search->bytes();
    if (cache) workspace=cache->bytes();
    workspace+=answers.capacity()+slots.capacity()*sizeof(size_t);
    for (int i=0;i<count;++i)
        if (bool(answers[i])!=(requests[i].after<=requests[i].q.k))
            throw std::runtime_error("timed fault answer mismatch");
    rusage peak{};
    getrusage(RUSAGE_SELF,&peak);
    const char* names[]={"index-interface","index-kernel","bidirectional","online-lru","grouped"};
    std::ofstream out(path,std::ios::app);
    out<<names[method]<<'\t'<<round<<'\t'<<count<<'\t'<<build<<'\t'<<query<<'\t'
       <<bytes<<'\t'<<workspace<<'\t'<<peak.ru_maxrss<<'\t'<<warm.size()<<'\n';
    if (!out) throw std::runtime_error("could not save query result");
}
}

int main(int argc,char** argv) {
    if (argc!=9) throw std::invalid_argument(
        "review_queries N EDGES SOURCES CAP SEED|WORKLOAD OUTPUT generate|measure|hot REPEATS");
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream in(argv[3]);
    std::vector<Node> sources;
    for (Node s; in>>s;) sources.push_back(s);
    const int cap=std::stoi(argv[4]);
    if (sources.empty() || (cap!=2 && cap!=4 && cap!=6)) throw std::invalid_argument("invalid protocol");
    const std::filesystem::path out=argv[6];
    const std::string mode=argv[7];
    if (mode=="generate") {
        std::filesystem::create_directories(out);
        generate(g,sources,cap,std::stoul(argv[5]),out,std::stoi(argv[8]));
        return 0;
    }
    auto requests=load(argv[5]);
    Requests warm;
    if (mode=="hot") {
        const auto reserve=std::min<size_t>(128,requests.size()/4);
        warm.assign(requests.end()-reserve,requests.end());
        requests.resize(requests.size()-reserve);
    }
    std::ofstream(out)<<"method\tround\tqueries\tbuild_ns\tquery_ns\tindex_bytes\tworkspace_bytes\tpeak_kib\twarmup\n";
    const int rounds=std::stoi(argv[8]);
    std::vector<int> counts{std::min<int>(100,requests.size())};
    if (counts.back()<int(requests.size())) counts.push_back(std::min<int>(1000,requests.size()));
    if (counts.back()<int(requests.size()) && requests.size()>=10000) counts.push_back(10000);
    const int methods=mode=="hot" ? 4 : 5;
    for (int count : counts) for (int round=0;round<rounds;++round) {
        for (int step=0;step<methods;++step) {
            const int method=(step+round)%methods;
            const pid_t child=fork();
            if (child<0) throw std::runtime_error("could not fork measurement worker");
            if (!child) {
                measure(g,sources,cap,requests,warm,method,round,count,out);
                _exit(0);
            }
            int status=0;
            if (waitpid(child,&status,0)!=child || status) {
                std::ofstream failure(out.string()+".failures",std::ios::app);
                failure<<method<<'\t'<<round<<'\t'<<count<<'\t'<<status<<'\n';
            }
        }
    }
}
