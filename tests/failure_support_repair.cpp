#include "../src/baselines/failure/support_repair.hpp"

#include <iostream>
#include <random>

using namespace fault_baseline;

namespace {

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

// Unrestricted forward BFS with the exact CSR failure ID skipped. Truncate
// only the final answers to test candidate H-boundary handling independently.
std::vector<int> oracle(const Graph& graph, Node source, Edge failed) {
    const auto& out=graph.side[1];
    std::vector<int> distance(graph.n,-1);
    std::vector<Node> queue{source};
    distance[source]=0;
    for (size_t i=0;i<queue.size();++i) {
        const Node u=queue[i];
        for (Edge e=out.offsets[u];e<out.offsets[u+1];++e) {
            const Node v=out.neighbors[e];
            if (e!=failed && distance[v]<0) {
                distance[v]=distance[u]+1;
                queue.push_back(v);
            }
        }
    }
    return distance;
}

Depth bounded(int d) {
    return d<0 || d>max_hops ? infinity : Depth(d);
}

uint64_t check(const Graph& graph) {
    uint64_t queries=0;
    const auto& out=graph.side[1];
    for (Node s=0;s<graph.n;++s) {
        std::vector<Node> reached;
        SupportRepairStats stats;
        const auto measured=SupportRepair(graph,s).build<true>(&reached,&stats);
        const auto timed=SupportRepair(graph,s).build();
        const auto original=oracle(graph,s,absent);
        uint64_t affected=0, faults=0, tight=0, ball_edges=0;
        require(measured.rank==timed.rank && measured.rows.size()==reached.size(),"rank layout");
        for (Node v=0;v<graph.n;++v) {
            const auto rank=timed.rank[v];
            require((bounded(original[v])<infinity)==(rank!=absent),"original source ball");
            if (rank==absent) continue;
            const auto& row=timed.rows[rank];
            const auto& counted=measured.rows[rank];
            require(reached.at(rank)==v && row.original==original[v],"native row");
            require(counted.parent==row.parent && counted.incoming==row.incoming &&
                    counted.original==row.original && counted.failed==row.failed,"counter mode changed row");
        }
        for (Node u=0;u<graph.n;++u) {
            for (Edge failed=out.offsets[u];failed<out.offsets[u+1];++failed) {
                const Node v=out.neighbors[failed];
                if (original[u]>=0 && original[u]<max_hops) {
                    ++ball_edges;
                    tight+=original[v]==original[u]+1;
                }
                const auto distances=oracle(graph,s,failed);
                bool changed=false;
                for (Node t=0;t<graph.n;++t) {
                    if (bounded(distances[t])>bounded(original[t])) {
                        ++affected;
                        changed=true;
                    }
                    for (int k=0;k<=max_hops;++k) {
                        const Query q{s,t,k,u,v,failed};
                        require(timed.allows(q)==(bounded(distances[t])<=k),"failed distance decision");
                        ++queries;
                    }
                }
                faults+=changed;
            }
        }
        require(stats.affected_targets==affected && stats.processed_faults==faults,"affected-set size");
        require(stats.ball_edges==ball_edges && stats.tight_edges==tight,"DAG shape");
    }
    return queries;
}

}

int main() {
    const Graph fork_join(5,{{0,1},{0,2},{1,3},{2,3},{3,4}});
    SupportRepairStats example;
    const auto index=SupportRepair(fork_join,0).build<true>(nullptr,&example);
    require(index.rows[index.rank[3]].parent==index.rank[1],"fixture tree parent");
    require(example.affected_targets==3 && example.support_scans==2 && example.boundary_scans==3 &&
            example.repair_scans==0 && example.support_resets==2,"five-vertex fixture counters");
    require(index.rows[index.rank[1]].failed[0]==infinity &&
            index.rows[index.rank[3]].failed[0]==2 && index.rows[index.rank[4]].failed[0]==3,
            "surviving alternate branch");

    uint64_t fixtures=check(fork_join);
    fixtures+=check(Graph(10,{{0,1},{1,2},{2,3},{3,4},{4,5},{5,6},{6,7},{0,8},{8,1},
                              {1,1},{0,8},{5,4},{3,2},{7,3},{8,9},{9,2}}));

    uint64_t exhaustive=0;
    std::vector<std::pair<Node,Node>> choices;
    for (Node u=0;u<4;++u) for (Node v=0;v<4;++v) if (u!=v) choices.emplace_back(u,v);
    for (unsigned mask=0;mask<(1u<<choices.size());++mask) {
        std::vector<std::pair<Node,Node>> edges;
        for (size_t i=0;i<choices.size();++i) if (mask&(1u<<i)) edges.push_back(choices[i]);
        exhaustive+=check(Graph(4,edges));
    }

    uint64_t random=0;
    std::mt19937 engine(74191);
    for (unsigned i=0;i<120;++i) {
        const Node n=7+i%23;
        std::vector<std::pair<Node,Node>> edges;
        for (Node u=0;u<n;++u) {
            if (u && i%3==0) edges.emplace_back(u-1,u);
            for (Node v=0;v<n;++v) {
                if (engine()%100>i%15) continue;
                edges.emplace_back(u,v);
                if (engine()%8==0) edges.emplace_back(u,v);
            }
        }
        random+=check(Graph(n,edges));
    }
    std::cout<<"fixtures="<<fixtures<<" exhaustive="<<exhaustive<<" random="<<random
             <<" total="<<fixtures+exhaustive+random<<'\n';
}
