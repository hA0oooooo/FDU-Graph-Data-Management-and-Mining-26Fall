#include "construct.hpp"
#include "joint.hpp"
#include <iostream>
#include <random>
#include <sstream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

using namespace failure_reach;
using Clock=std::chrono::steady_clock;
using Rows=std::vector<RankRow>;
constexpr size_t count=4096;
constexpr int replay=8;
constexpr std::array names{"staged","write","tight","joint","direct","fused","inplace","push","repair"};

Rows build(const Graph& g,const std::vector<Node>& sources,int h,int arm,ConstructStats* diag) {
    if (arm>=4) return construct(g,sources,h,std::array{0,1,3,5,6}[arm-4],diag);
    JointBuilder builder(g);
    Rows rows;
    rows.reserve(sources.size());
    for (Node s:sources) rows.push_back(builder.build(s,h,arm&1,arm&2,diag));
    return rows;
}

// Use the same two failures for all methods. Query generation and truth
// computation are performed in the parent, outside the measured children.
struct Panel {
    std::vector<Query> queries;
    std::vector<uint8_t> answers;
    uint64_t inputs=0,truth=0,flips=0,yes=0;
    void prepare(const Graph& g,Node s) {
        const auto& adj=g.side[1];
        std::vector<uint8_t> tree(adj.neighbors.size());
        std::vector<Node> queue;
        auto bfs=[&](Edge omit) {
            std::vector<uint8_t> d(g.n,7);
            queue.assign(1,s);
            d[s]=0;
            for (size_t i=0;i<queue.size();++i) {
                Node u=queue[i];
                if (d[u]==6) break;
                for (Edge e=adj.offsets[u];e<adj.offsets[u+1];++e) {
                    Node v=adj.neighbors[e];
                    if (e==omit || d[v]!=7) continue;
                    if (omit==UINT32_MAX) tree[e]=1;
                    d[v]=d[u]+1;
                    queue.push_back(v);
                }
            }
            return d;
        };
        auto before=bfs(UINT32_MAX);
        auto reached=queue;
        Edge a=adj.offsets[s];
        while (a<adj.offsets[s+1] && !tree[a]) ++a;
        if(a==adj.offsets[s+1]) throw std::logic_error("no tree edge");
        Edge b=s%tree.size();
        while (tree[b]) b=(b+1)%tree.size();
        auto after=bfs(a);
        auto control=bfs(b);
        if (control!=before) throw std::logic_error("non-tree edge changed distances");
        const Node tail=std::upper_bound(adj.offsets.begin(),adj.offsets.end(),b)-adj.offsets.begin()-1;
        std::mt19937 rng(s^61511);
        inputs=truth=14695981039346656037ULL;
        auto mix=[](uint64_t& value,Node n){value=(value^n)*1099511628211ULL;};
        mix(inputs,s);
        for (size_t i=0;i<count;++i) {
            bool useTree=i%2==0;
            Edge e=useTree?a:b;
            Node v=(i/2)%4==0 ? rng()%g.n : reached[1+rng()%(reached.size()-1)];
            if (i%64==0) v=adj.neighbors[a];
            int k=(i/8)%4==3 ? int(rng()%7) : std::clamp(int(before[v])+int((i/8)%4)-1,0,6);
            bool answer=k>=(useTree?after[v]:control[v]);
            queries.push_back({s,v,k,useTree?s:tail,adj.neighbors[e],e});
            answers.push_back(answer);
            yes+=answer;
            flips+=before[v]<=k && !answer;
            mix(inputs,v); mix(inputs,k); mix(inputs,e); mix(truth,answer);
        }
    }
};

void run(const Graph& g,const std::vector<Node>& roots,int h,int r,int arm,const Panel& q) {
    ConstructStats stats;
    auto started=Clock::now();
    auto rows=build(g,roots,h,arm,r<0?&stats:nullptr);
    auto elapsed=[](auto t){return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-t).count();};
    auto ns=elapsed(started);
    rusage usage{};
    getrusage(RUSAGE_SELF,&usage);
    long long first=0,hot=0;
    if (h==6 && roots.size()==1) {
        std::vector<uint8_t> out(count*replay);
        auto respond=[&](int passes) {
            auto t=Clock::now();
            for (int j=0;j<passes;++j)
                for (size_t i=0;i<count;++i)
                    out[count*j+i]=rows.front().allows(q.queries[i]);
            auto dt=elapsed(t);
            for (int j=0;j<passes;++j)
                if(!std::equal(q.answers.begin(),q.answers.end(),out.begin()+count*j))
                    throw std::logic_error("wrong answer");
            return dt;
        };
        first=respond(1);
        hot=respond(replay);
    }
    Count bytes=0;
    for (const auto& row:rows) bytes+=row.bytes()+sizeof(row);
    std::cout<<names[arm]<<'\t'<<ns<<'\t'<<bytes<<'\t'<<usage.ru_maxrss<<'\t'<<canonical(rows)
             <<'\t'<<stats.scans<<'\t'<<stats.extra<<'\t'<<stats.primary<<'\t'<<stats.secondary
             <<'\t'<<first<<'\t'<<hot<<'\t'<<(first?q.inputs:0)<<'\t'<<(first?q.truth:0)
             <<'\t'<<(first?q.yes:0)<<'\t'<<(first?q.flips:0)<<std::endl;
}

int main(int argc,char** argv) {
    if(argc!=3) return 1;
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    int h,r;
    Node last=UINT32_MAX;
    Panel q;
    std::string ids,order;
    while(std::cin>>h>>r>>ids>>order) {
        std::istringstream stream(ids);
        std::vector<Node> roots;
        for(std::string id;std::getline(stream,id,',');) roots.push_back(std::stoul(id));
        if (h==6 && roots.size()==1 && roots[0]!=last) {
            q={};
            last=roots[0];
            q.prepare(g,last);
        }
        for(char c:order) {
            auto pid=fork();
            if(!pid) {
                run(g,roots,h,r,c-'0',q);
                _exit(0);
            }
            int status;
            if(pid<0 || waitpid(pid,&status,0)!=pid || status) return 2;
        }
    }
}
