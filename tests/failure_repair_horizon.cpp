#include "../src/baselines/failure/subtree.hpp"
#include "../src/baselines/failure/support_repair.hpp"
#include "../src/failure_reachability/replacement_layout.hpp"

#include <iostream>
#include <random>

namespace {
using namespace fault_baseline;
using failure_reach::Count;
using failure_reach::RankBuilder;
using failure_reach::RankRow;
using failure_reach::encode_replacements;

void require(bool condition,const char* message) {
    if (!condition) throw std::runtime_error(message);
}

std::vector<int> oracle(const Graph& g,Node source,Edge failed) {
    const auto& out=g.side[1];
    std::vector<int> distance(g.n,-1);
    std::vector<Node> queue{source};
    distance[source]=0;
    for (size_t i=0;i<queue.size();++i) {
        const Node u=queue[i];
        for (Edge e=out.offsets[u];e<out.offsets[u+1];++e) {
            const Node v=out.neighbors[e];
            if (e==failed || distance[v]>=0) continue;
            distance[v]=distance[u]+1;
            queue.push_back(v);
        }
    }
    return distance;
}

bool within(int distance,int cap) {
    return distance>=0 && distance<=cap;
}

void same_row(const RankRow& a,const RankRow& b) {
    require(a.cap==b.cap && a.bytes()==b.bytes() && a.masks==b.masks && a.prefix==b.prefix,
            "common layout differs");
    for (Node v=0;v<a.nodes;++v) {
        const auto* x=a.lookup(v);
        const auto* y=b.lookup(v);
        require(bool(x)==bool(y),"target presence differs");
        if (!x) continue;
        require(x->first==y->first && x->size==y->size,
                "first arrival or certificate size differs");
        for (int i=0;i<x->size;++i)
            require(x->edges[i]==y->edges[i] && x->last[i]==y->last[i],
                    "normalized fault interval differs");
    }
}

void check_distances(const ReplacementTable& index,Node target,int cap,
                     const std::vector<std::vector<int>>& deleted) {
    const Node rank=index.rank[target];
    const auto& answer=index.rows[rank];
    for (Node r=rank;index.rows[r].original;r=index.rows[r].parent) {
        const auto& step=index.rows[r];
        const int actual=deleted[step.incoming][target];
        const Depth expected=within(actual,cap) ? Depth(actual) : infinity;
        require(answer.failed[step.original-1]==expected,"wrong bounded replacement distance");
    }
}

struct Totals {
    uint64_t cap_cases=0, checked_records=0, queries=0;
};

void check(const Graph& g,Totals& totals) {
    const auto& out=g.side[1];
    const auto& in=g.side[0];
    for (Node s=0;s<g.n;++s) {
        const auto original=oracle(g,s,absent);
        std::vector<std::vector<int>> deleted;
        for (Edge e=0;e<out.neighbors.size();++e) deleted.push_back(oracle(g,s,e));

        for (int cap=0;cap<=max_hops;++cap) {
            ++totals.cap_cases;
            std::vector<Node> support_targets,subtree_targets;
            SupportRepairStats support_stats;
            SubtreeRepairStats subtree_stats;
            const auto support=SupportRepair(g,s,cap).build<true>(&support_targets,&support_stats);
            const auto subtree=SubtreeSSRP(g,s,cap).build<true>(&subtree_targets,&subtree_stats);
            const auto direct=RankBuilder(g).build(s,cap);
            require(support_targets==subtree_targets,"bounded BFS order differs");
            same_row(direct,encode_replacements(g,s,support,support_targets,cap));
            same_row(direct,encode_replacements(g,s,subtree,subtree_targets,cap));

            Count ball_edges=0,tight_edges=0;
            for (Node v=0;v<g.n;++v) {
                const bool reached=within(original[v],cap);
                require(reached==(support.rank[v]!=absent) && reached==(subtree.rank[v]!=absent),
                        "wrong original ball");
                if (!reached) continue;
                ++totals.checked_records;
                require(support.rows[support.rank[v]].original==original[v] &&
                        subtree.rows[subtree.rank[v]].original==original[v],"wrong original distance");
                check_distances(support,v,cap,deleted);
                check_distances(subtree,v,cap,deleted);
                if (original[v]==cap) continue;
                ball_edges+=out.degree(v);
                for (Edge e=out.offsets[v];e<out.offsets[v+1];++e)
                    tight_edges+=original[out.neighbors[e]]==original[v]+1;
            }
            require(support_stats.ball_edges==ball_edges && subtree_stats.ball_edges==ball_edges &&
                    support_stats.tight_edges==tight_edges,"work counters exceed or miss original ball");

            Count affected=0,boundary=0,repair=0;
            for (Node u=0;u<g.n;++u) {
                for (Edge e=out.offsets[u];e<out.offsets[u+1];++e) {
                    for (Node t=0;t<g.n;++t) {
                        const int answer=deleted[e][t];
                        if (within(original[t],cap) && (answer<0 || answer>original[t])) {
                            ++affected;
                            boundary+=in.degree(t);
                            if (answer>=0 && answer<cap) repair+=out.degree(t);
                        }
                        for (int k=0;k<=cap;++k) {
                            const Query q{s,t,k,u,out.neighbors[e],e};
                            const bool expected=within(answer,k);
                            require(direct.allows(q)==expected && support.allows(q)==expected &&
                                    subtree.allows(q)==expected,"deleted-edge BFS mismatch");
                            ++totals.queries;
                        }
                    }
                }
            }
            require(support_stats.affected_targets==affected && support_stats.boundary_scans==boundary &&
                    support_stats.repair_scans==repair,"support repair counters differ from oracle");
            require(subtree_stats.candidate_pairs>=affected && subtree_stats.boundary_scans>=boundary,
                    "subtree did not cover every changed pair");
        }
    }
}
}

int main() {
    Totals totals;
    // One short edge has a seven-hop replacement. Another has an in-bound
    // detour. The reverse arc, self-loop and duplicated arc have distinct IDs.
    check(Graph(10,{{0,7},{0,1},{1,2},{2,3},{3,4},{4,5},{5,6},{6,7},
                    {7,0},{7,7},{1,8},{8,1},{1,8},{8,9},{2,9}}),totals);
    check(Graph(4,{}),totals);
    std::vector<std::pair<Node,Node>> choices;
    for (Node u=0;u<4;++u) for (Node v=0;v<4;++v)
        if (u!=v) choices.emplace_back(u,v);
    for (unsigned mask=0;mask<(1u<<choices.size());++mask) {
        std::vector<std::pair<Node,Node>> edges;
        for (size_t i=0;i<choices.size();++i)
            if (mask&(1u<<i)) edges.push_back(choices[i]);
        check(Graph(4,edges),totals);
    }

    std::mt19937 rng(564103);
    for (unsigned i=0;i<36;++i) {
        const Node n=7+i%14;
        std::vector<std::pair<Node,Node>> edges;
        for (Node u=0;u<n;++u) {
            if (u+1<n && i%2==0) edges.emplace_back(u,u+1);
            for (Node v=0;v<n;++v) {
                if (rng()%100>=3+i%16) continue;
                edges.emplace_back(u,v);
                if (rng()%9==0) edges.emplace_back(u,v);
            }
        }
        check(Graph(n,edges),totals);
    }

    for (int invalid:{-1,max_hops+1}) {
        const Graph graph(1,{});
        try {
            SupportRepair(graph,0,invalid).build();
            throw std::logic_error("support accepted an invalid hop limit");
        } catch (const std::out_of_range&) {}
        try {
            SubtreeSSRP(graph,0,invalid).build();
            throw std::logic_error("subtree accepted an invalid hop limit");
        } catch (const std::out_of_range&) {}
    }
    std::cout<<"H=0..6 source/horizon cases="<<totals.cap_cases
             <<" canonical reachable records="<<totals.checked_records
             <<" independent deleted-edge query positions="<<totals.queries
             <<" methods per position=3\n";
}
