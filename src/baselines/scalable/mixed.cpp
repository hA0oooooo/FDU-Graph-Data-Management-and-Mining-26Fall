#define main scalable_fixed_cli
#include "scalable.cpp"
#undef main
#include <array>
#include <memory>
#include <iomanip>

struct FixedLayers {
    Layer first, second;
    explicit FixedLayers(Index&& built)
        : first(std::move(built.first)), second(std::move(built.second)) {}
    bool removed(int v) const { return first.rank[v]>=0 || second.rank[v]>=0; }
};

// All thresholds share the original adjacency and the BiBFS scratch space.
// Ignoring D1/D2 hubs at expansion gives exactly their residual induced graph.
struct MixedScalable {
    const Graph& graph;
    std::array<std::unique_ptr<FixedLayers>,3> stores;
    vector<int> visited[2], frontier[2], next;
    int stamp = 0;
    MixedScalable(const Graph& g, int b, int d2cap) : graph(g) {
        for (int i=0; i<3; ++i)
            stores[i]=std::make_unique<FixedLayers>(Index(g,2*(i+1),b,d2cap));
        for (auto& side: visited) side.assign(g.out.size(),0);
    }
    bool query(const Query& q) {
        const auto& idx=*stores[q.k/2-1];
        int s=q.s, t=q.t, k=q.k;
        if (s==t) return true;
        if (idx.first.rank[s]>=0 || idx.first.rank[t]>=0)
            return idx.first.through(s,t,k)<=k;
        if (idx.second.rank[s]>=0 || idx.second.rank[t]>=0)
            return idx.second.through(s,t,k)<=k || idx.first.through(s,t,k)<=k;
        if (idx.first.through(s,t,k)<=k || idx.second.through(s,t,k)<=k) return true;
        ++stamp;
        frontier[0].assign(1,s); frontier[1].assign(1,t);
        visited[0][s]=stamp; visited[1][t]=stamp;
        for (int level=0; level<k; ++level) {
            int side=level%2;
            const auto& adj=side ? graph.in : graph.out;
            next.clear();
            for (int u:frontier[side]) for (int v:adj[u]) {
                if (idx.removed(v)) continue;
                if (visited[1-side][v]==stamp) return true;
                if (visited[side][v]!=stamp) {
                    visited[side][v]=stamp;
                    next.push_back(v);
                }
            }
            if (next.empty()) break;
            next.swap(frontier[side]);
        }
        return false;
    }
    uint64_t allocated_bytes() const {
        uint64_t bytes=0;
        for (const auto& p:stores) bytes+=p->first.allocated_bytes()+p->second.allocated_bytes();
        return bytes;
    }
};

int main(int argc,char** argv) {
    if (argc!=8) return 2;
    if (std::string(argv[4])=="general") return scalable_fixed_cli(argc,argv);
    if (std::string(argv[4])!="mixed") throw std::invalid_argument("expected mixed or general");
    int n=std::stoi(argv[1]), b=std::stoi(argv[5]), d2cap=std::stoi(argv[6]);
    Graph g(n);
    std::ifstream edges(argv[2]), work(argv[3]);
    if (!edges || !work) throw std::runtime_error("missing graph or query input");
    int u,v;
    while (edges>>u>>v) g.add(u,v);
    for (auto* adj: {&g.out,&g.in}) for (auto& row:*adj) {
        if (!std::is_sorted(row.begin(),row.end())) std::sort(row.begin(),row.end());
        row.erase(std::unique(row.begin(),row.end()),row.end());
    }
    vector<Query> qs;
    std::string header; std::getline(work,header);
    Query q;
    int distance;
    while (work>>q.s>>q.t>>q.k>>distance) {
        if(q.s<0 || q.t<0 || q.s>=n || q.t>=n || (q.k!=2 && q.k!=4 && q.k!=6))
            throw std::invalid_argument("invalid mixed query");
        qs.push_back(q);
    }
    const auto start=Clock::now();
    MixedScalable index(g,b,d2cap);
    double build=seconds(start);
    uint64_t ready=khop_bench::rss_kib();
    auto measured=khop_bench::measure(qs.size(),[&](size_t i){return index.query(qs[i]);});
    std::ofstream answers(argv[7]);
    for (auto bit:measured.answers) answers<<int(bit)<<'\n';
    if (!answers) throw std::runtime_error("cannot save answers");
    std::cout<<std::setprecision(15)<<"{\"build_s\":"<<build<<",\"n_queries\":"<<qs.size()
             <<",\"median_queries_s\":"<<measured.median_ns/1e9<<",\"queries_s\":"<<measured.first_ns/1e9
             <<",\"query_repeats\":"<<measured.repeats<<",\"ready_rss_kib\":"<<ready
             <<",\"index_allocated_bytes\":"<<index.allocated_bytes()<<",\"threshold_bytes\":[";
    for (int i=0;i<3;++i) {
        const auto& p=index.stores[i];
        if (i) std::cout<<",";
        std::cout<<p->first.allocated_bytes()+p->second.allocated_bytes();
    }
    std::cout<<"]}\n";
    return 0;
}
