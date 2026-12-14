#include "construct.hpp"
#include <chrono>
#include <iostream>
#include <sstream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

using namespace failure_reach;
using Clock=std::chrono::steady_clock;

// Check the full target column after deleting a path edge and an edge
// outside the source's BFS tree. This work is outside the measured region.
std::pair<Edge,Edge> oracle(const Graph& g,const RankRow& row) {
    const auto& a=g.side[1];
    std::vector<uint8_t> tree(a.neighbors.size());
    auto bfs=[&](Edge omit) {
        std::vector<uint8_t> d(g.n,unreachable);
        std::vector<Node> q{row.source};
        d[row.source]=0;
        for (size_t i=0;i<q.size();++i) {
            Node u=q[i];
            if (d[u]==row.cap) break;
            for (Edge e=a.offsets[u];e<a.offsets[u+1];++e) {
                Node v=a.neighbors[e];
                if (e==omit || d[v]!=unreachable) continue;
                if (omit==UINT32_MAX) tree[e]=1;
                d[v]=d[u]+1;
                q.push_back(v);
            }
        }
        for (Node t=0;t<g.n;++t) {
            const auto* m=row.lookup(t);
            int got=m?m->first:unreachable;
            if (m) for(int j=0;j<m->size;++j)
                if (m->edges[j]==omit) got=m->last[j]==row.cap?unreachable:m->last[j]+1;
            if (got!=d[t]) throw std::logic_error("BFS check failed");
        }
    };
    bfs(UINT32_MAX);
    Edge path=a.offsets[row.source];
    while(path<a.offsets[row.source+1] && !tree[path]) ++path;
    Edge other=row.source%tree.size();
    while(tree[other]) other=(other+1)%tree.size();
    if (path==a.offsets[row.source+1]) throw std::logic_error("no path");
    bfs(path);
    bfs(other);
    return {path,other};
}

void run(const Graph& g,const std::vector<Node>& roots,int h,int round,int method) {
    ConstructStats a;
    auto start=Clock::now();
    auto rows=construct(g,roots,h,method,round<0?&a:nullptr);
    auto ns=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
    rusage ru{};
    getrusage(RUSAGE_SELF,&ru);
    Count bytes=0;
    for (const auto& row:rows) bytes+=row.bytes()+sizeof(row);
    auto checksum=canonical(rows);
    std::pair<Edge,Edge> sample{UINT32_MAX,UINT32_MAX};
    if (method==0 && round<0 && h==6 && roots.size()==1) sample=oracle(g,rows[0]);
    std::cout<<constructions[method]<<'\t'<<ns<<'\t'<<bytes<<'\t'<<ru.ru_maxrss<<'\t'
             <<checksum<<'\t'<<a.scans<<'\t'<<a.extra<<'\t'<<a.primary<<'\t'<<a.secondary
             <<'\t'<<sample.first<<'\t'<<sample.second<<std::endl;
}

// A worker loads the graph once. Each line specifies a complete paired round.
int main(int argc,char** argv) {
    if (argc!=3) return 1;
    auto g=Graph::load(std::stoul(argv[1]),argv[2]);
    int h,r;
    std::string ids,order;
    while (std::cin>>h>>r>>ids>>order) {
        std::istringstream list(ids);
        std::vector<Node> roots;
        for (std::string id;std::getline(list,id,',');) roots.push_back(std::stoul(id));
        for (char item:order) {
            auto pid=fork();
            if (!pid) {
                run(g,roots,h,r,item-'0');
                _exit(0);
            }
            int status;
            if(pid<0 || waitpid(pid,&status,0)!=pid || status) return 2;
        }
    }
}
