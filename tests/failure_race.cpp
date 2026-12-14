#include "../src/failure_reachability/layer_policy.hpp"
#include "../src/failure_reachability/layer_race.hpp"
#include <iostream>
#include <random>

namespace {
using namespace failure_reach;
using Arc=std::pair<Node,Node>;
Count cases,checks,resumed,bi_wins,reverse_wins,peak_extra;
void require(bool x,const char* why) {
    if(!x)throw std::logic_error(why);
}

void verify(const Graph& g,Node s,const std::vector<Query>& queries) {
    std::vector<std::vector<int>> distance(g.side[1].neighbors.size());
    const auto& out=g.side[1];
    for(const auto& q:queries) {
        auto& d=distance[q.failed];
        if(!d.empty())continue;
        d.assign(g.n,max_hops+1);
        d[s]=0;
        std::vector<Node> queue{s};
        for(size_t i=0;i<queue.size();++i) {
            const Node x=queue[i];
            if(d[x]==max_hops)break;
            for(Edge e=out.offsets[x];e<out.offsets[x+1];++e) {
                const Node y=out.neighbors[e];
                if(e!=q.failed && d[y]>d[x]+1){d[y]=d[x]+1;queue.push_back(y);}
            }
        }
    }
    LayerRace race(g);
    SparseSearch sparse(g);
    std::array<std::vector<Count>,2> paths;
    for(int h=0;h<=max_hops;++h) {
        Layer full(g,s,h,-1,1,1<<28);
        const auto& p=full.prefix();
        for(const auto& q:queries) {
            ++cases;
            const bool truth=distance[q.failed][q.t]<=q.k;
            const int depth=p.radius();
            RaceTrace t;
            require(race.allows(q,p,16,&t,true,depth)==truth,"answer");
            if(!t.scans) {
                require(t.credit_tight==0 && t.credit_boundary==0 && t.credit_root==0,"free answer");
                continue;
            }
            LayerTrace ref;
            require(full.allows(q,&ref)==truth && !ref.fallback,"independent DFS");
            require(sparse.run(q)==truth,"independent bidirectional BFS");
            const Count best=std::min(ref.probes,sparse.scans);
            auto encode=[](unsigned side,Edge edge){return (Count(side)<<32)|edge;};
            for(bool rev:{false,true}) {
                paths[rev].clear();
                auto record=[&](unsigned d,Edge e,bool r) {
                    require(r==rev,"unblocked direction");
                    paths[r].push_back(encode(d,e));
                };
                require(race.observed(q,p,UINT32_MAX,&t,rev,depth,record)==truth,"unblocked answer");
                require(paths[rev].size()==(rev?ref.probes:sparse.scans),"unblocked work");
            }
            for(unsigned block:{1u,2u,3u,16u,64u})for(bool rev:{false,true}) {
                Count read[2]={};
                auto audit=[&](unsigned d,Edge e,bool r){
                    const auto i=read[r]++;
                    require(i<paths[r].size() && paths[r][i]==encode(d,e),"resumption changed read");
                };
                require(race.observed(q,p,block,&t,rev,depth,audit)==truth,"resumed answer");
                require(t.probes==read[1] && t.scans==read[0]+read[1],"read counters");
                require(t.scans<=2*best+block,"race bound");
                require(t.credit_root<=t.credit_boundary && t.credit_boundary<=t.credit_tight &&
                        t.credit_tight<=t.scans,"credit order");
                const Count root=(q.k==depth+1 && !p.contains(q.t))?t.scans:0;
                require(t.credit_root==root,"root credit");
                if(t.fallback) {
                    ++bi_wins;
                    require(read[0]==sparse.scans && t.credit_tight==root,"unfinished subproof");
                } else {
                    ++reverse_wins;
                    require(read[1]==ref.probes,"incomplete DFS");
                    require(t.credit_boundary==(root?root:ref.credit_boundary) &&
                            t.credit_tight==(root?root:ref.credit_tight),"DFS subtree credit");
                }
                if(read[0]>block || read[1]>block)++resumed;
                if(t.scans>2*best)peak_extra=std::max(peak_extra,t.scans-2*best);
                ++checks;
            }
        }
        if(p.radius()==max_hops)break;
    }
}

void exhaustive(Node n,unsigned base) {
    unsigned graphs=1;
    for(unsigned i=0;i<n*(n-1);++i)graphs*=base;
    for(unsigned mask=1;mask<graphs;++mask) {
        unsigned m=mask;
        std::vector<Arc> edges;
        for(Node u=0;u<n;++u)for(Node v=0;v<n;++v)if(u!=v) {
            edges.insert(edges.end(),m%base,Arc{u,v});
            m/=base;
        }
        Graph g(n,edges);
        for(Node s=0;s<n;++s) {
            std::vector<Query> q;
            for(Edge e=0;e<edges.size();++e)
                for(Node t=0;t<n;++t)for(int k=0;k<=max_hops;++k)
                    q.push_back({s,t,k,edges[e].first,edges[e].second,e});
            verify(g,s,q);
        }
    }
}

// Keep the failed arc first for all three placements of the surviving predecessor.
void broad_layer() {
    for(unsigned n:{16u,256u,4100u})for(unsigned position:{1u,n/2,n-1}) {
        std::vector<Arc> edges{{0,1},{0,2}};
        for(unsigned j=1;j<n;++j)edges.emplace_back(j==position?2:j+2,1);
        for(unsigned j=1;j<=std::min(2040u,n-1);++j)edges.emplace_back(2,n+j+2);
        const Graph g(n+2043,edges);
        Query q{0,1,2,0,1,0};
        LayerPrefix p(g,0,0);
        LayerRace race(g);
        for(unsigned block:{16u,64u})for(bool rev:{true,false}) {
            RaceTrace t;
            require(race.allows(q,p,block,&t,rev,0),"two-hop bypass");
            require(t.scans==(!rev?3:position+2<=block?position+2:block+3),"wide case reads");
            std::cout<<n<<' '<<position<<' '<<block<<' '<<rev<<' '<<t.scans<<'\n';
        }
    }
}
}

int main() {
    exhaustive(3,3);
    exhaustive(4,2);
    std::mt19937 rng(8409);
    for(unsigned i=0;i<32;++i) {
        std::vector<Arc> edges;
        for(unsigned j=0;j<32;++j)edges.emplace_back(rng()%12,rng()%12);
        Graph g(12,edges);
        std::vector<Query> qs;
        for(unsigned j=0;j<400;++j) {
            const auto& out=g.side[1];
            Edge e=rng()%edges.size();
            Node u=std::upper_bound(out.offsets.begin(),out.offsets.end(),e)-out.offsets.begin()-1;
            qs.push_back({i%12,Node(rng()%12),int(rng()%7),u,out.neighbors[e],e});
        }
        verify(g,i%12,qs);
    }
    broad_layer();
    std::cout<<"positions="<<cases<<" races="<<checks<<" resumed="<<resumed<<" bi="<<bi_wins
             <<" reverse="<<reverse_wins<<" max_above_double="<<peak_extra<<'\n';
}

