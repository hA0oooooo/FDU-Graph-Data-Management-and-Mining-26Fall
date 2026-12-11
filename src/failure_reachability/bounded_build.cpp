#include "sparse_build.hpp"
#include "replacement_layout.hpp"
#include "../baselines/failure/subtree.hpp"
#include "../baselines/failure/support_repair.hpp"
#include <chrono>
#include <iostream>
#include <random>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using Clock = std::chrono::steady_clock;
constexpr int methods = 4, rounds = 5, replays = 128;
const std::array<std::string,methods> names{"candidate","direct","support","subtree"};
auto ns(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}
long peak_kib() {
    rusage r{};
    if (getrusage(RUSAGE_SELF,&r)) throw std::runtime_error("getrusage");
    return r.ru_maxrss;
}
template<class Action>
void isolated(Action action) {
    auto pid=fork();
    if(pid<0) throw std::runtime_error("fork");
    if(!pid) {
        action();
        std::cout.flush();
        _exit(std::cout ? 0 : 1);
    }
    int status=0;
    if(waitpid(pid,&status,0)!=pid || status) throw std::runtime_error("measurement child");
}
RankRow build(const Graph& g,Node s,int i) {
    if(i==0) return build_sparse_rank(g,s,max_hops);
    if(i==1) return RankBuilder(g).build(s,max_hops);
    std::vector<Node> reached;
    auto table=i==2 ? fault_baseline::SupportRepair(g,s).build(&reached)
                    : fault_baseline::SubtreeSSRP(g,s).build(&reached);
    return encode_replacements(g,s,table,reached);
}
void same_row(const RankRow& a,const RankRow& b) {
    if(a.masks!=b.masks || a.prefix!=b.prefix || a.values.size()!=b.values.size() ||
       a.packed.rows.size()!=b.packed.rows.size() || a.bytes()!=b.bytes())
        throw std::runtime_error("row directory or size mismatch");
    for(Node v=0;v<a.nodes;++v) {
        auto x=a.lookup(v),y=b.lookup(v);
        if(bool(x)!=bool(y)) throw std::runtime_error("target presence");
        if(x && (x->first!=y->first || x->size!=y->size ||
           !std::equal(x->edges.begin(),x->edges.begin()+x->size,y->edges.begin()) ||
           !std::equal(x->last.begin(),x->last.begin()+x->size,y->last.begin())))
            throw std::runtime_error("canonical record mismatch");
    }
}
struct Request { Query query; bool truth; };
std::vector<Request> oracle_stream(const Graph& g,Node s) {
    std::mt19937 rng(512421+s);
    const Tree tree(g,s,max_hops);
    Search bfs(g);
    const auto& adj=g.side[1];
    std::vector<Request> stream;
    for(size_t j=0;j<48;++j) {
        Edge e=rng()%adj.neighbors.size();
        Node t=rng()%g.n;
        int k=j%7;
        if(j%2 && tree.queue.size()>1) {
            t=tree.queue[1+rng()%(tree.queue.size()-1)];
            Node v=t;
            for(int back=rng()%tree.distance[t];back>0;--back) v=tree.parent[v];
            e=tree.link[v];
            k=std::min(max_hops,tree.distance[t]+int(j%3));
        }
        if(j%12==0) t=s;
        const Node tail=std::upper_bound(adj.offsets.begin(),adj.offsets.end(),e)-adj.offsets.begin()-1;
        Query q{s,t,k,tail,adj.neighbors[e],e};
        stream.push_back({q,bfs.run(q,false)});
    }
    return stream;
}
void run(const Graph& g,Node s,const std::string& path) {
    // Compute the truth in a separate process to keep its whole-graph scratch
    // allocations out of the four builders' inherited allocator state.
    isolated([&]{
        const auto stream=oracle_stream(g,s);
        std::ofstream file(path);
        for(const auto& r:stream) {
            const auto& q=r.query;
            file<<q.s<<' '<<q.t<<' '<<q.k<<' '<<q.u<<' '<<q.v<<' '<<q.failed<<' '<<r.truth<<'\n';
        }
        file.close();
        if(!file) throw std::runtime_error("oracle output");
    });
    std::vector<Request> stream;
    std::ifstream input(path);
    for(Request r;input>>r.query.s>>r.query.t>>r.query.k>>r.query.u>>r.query.v>>r.query.failed>>r.truth;) stream.push_back(r);
    if(!input.eof() || stream.size()!=48) throw std::runtime_error("oracle input");
    isolated([&]{
        SparseBuildStats probe;
        auto start=Clock::now();
        if(g.n>=sparse_build_min_nodes) sparse_build_detail::bounded_ball(g,s,max_hops,&probe);
        const auto probe_ns=ns(start);
        const auto direct=build(g,s,1);
        for(int variant:{0,2,3}) same_row(direct,build(g,s,variant));
        uint64_t reached=0;
        for(Node v=0;v<g.n;++v) reached+=bool(direct.lookup(v));
        std::cout<<s<<"\t-1\tvalidation\t0\t0\t0\t0\t"<<direct.bytes()+sizeof(RankRow)+sizeof(Node)
                 <<'\t'<<reached<<'\t'<<probe.local<<'\t'<<probe.probe_edges<<'\t'<<probe.local_vertices
                 <<'\t'<<probe_ns<<'\t'<<stream.size()<<"\n";
    });
    for(int round=0;round<rounds;++round) for(int j=0;j<methods;++j) {
        int i=(s%methods+round+j)%methods;
        isolated([&]{
            const auto base=peak_kib();
            auto start=Clock::now();
            auto row=build(g,s,i);
            const auto cost=ns(start);
            const auto peak=peak_kib();
            size_t ones=0;
            for(const auto& req:stream) {
                if(row.allows(req.query)!=req.truth) throw std::runtime_error("independent BFS mismatch");
                ones+=req.truth;
            }
            size_t sum=0;
            start=Clock::now();
            for(int r=0;r<replays;++r) {
                // The barrier forces real iterations on the unchanged hot batch.
                asm volatile("" ::: "memory");
                for(const auto& req:stream) sum+=row.allows(req.query);
            }
            const auto hot=ns(start);
            if(sum!=ones*replays) throw std::runtime_error("timed answer mismatch");
            std::cout<<s<<'\t'<<round<<'\t'<<names[i]<<'\t'<<cost<<'\t'<<hot<<'\t'<<base<<'\t'<<peak
                     <<'\t'<<row.bytes()+sizeof(RankRow)+sizeof(Node)<<"\t0\t0\t0\t0\t0\t"<<stream.size()<<"\n";
        });
    }
}
}
int main(int argc,char**argv) {
    if(argc<5) throw std::invalid_argument("bounded_build N EDGES QUERY_CACHE SOURCE...");
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    std::cout<<"source\tround\tmethod\tbuild_ns\thot_ns\tinitial_rss_KiB\tpeak_rss_KiB\tindex_B\treached\tlocal\tprobe_arcs\tprobe_vertices\tprobe_ns\toracle_requests\n"<<std::flush;
    for(int i=4;i<argc;++i) {
        Node s=std::stoul(argv[i]);
        run(g,s,std::string(argv[3])+"/"+std::to_string(s)+".tsv");
    }
}
