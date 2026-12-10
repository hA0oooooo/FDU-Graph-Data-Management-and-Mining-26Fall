#include "mechanism_input.hpp"
#include "rank.hpp"
#include "../baselines/failure/support_repair.hpp"

#include <iostream>

namespace {
using namespace failure_reach;
using namespace fault_baseline;

void diagnose(const Graph& graph, Node source, const std::string& label, uint64_t load_ns) {
    SupportRepairStats work;
    const auto table=SupportRepair(graph,source).build<true,true>(nullptr,&work);
    const RootedBall ball(graph,source);
    uint64_t old_pairs=0,old_boundary=0,old_inside=0;
    for (Node head:ball.tree.queue) {
        if (head==source || ball.tree.alternate[head]) continue;
        const auto root=ball.index.rank[head];
        const auto slot=ball.index.rows[root].original-1;
        for (auto at=ball.first[root];at<ball.end[root];++at) {
            const Node v=ball.preorder[at];
            ++old_pairs;
            old_boundary+=graph.side[0].degree(v);
            // A non-stale subtree bucket entry with replacement distance < H
            // expands exactly once, even when there are multiple boundary seeds.
            if (table.rows[table.rank[v]].failed[slot]<max_hops)
                old_inside+=graph.side[1].degree(v);
        }
    }

    const auto direct=RankBuilder(graph).build(source,max_hops);
    uint64_t records=0,weighted_indegree=0,weighted_tight=0,weighted_expansions=0;
    for (Node v:ball.tree.queue) {
        const auto& entry=*direct.lookup(v);
        const uint64_t b=entry.size;
        records+=b;
        weighted_indegree+=b*graph.side[0].degree(v);
        if (entry.first==max_hops || !b) continue;
        const auto& out=graph.side[1];
        for (Edge e=out.offsets[v];e<out.offsets[v+1];++e) {
            const Node u=out.neighbors[e];
            if (ball.tree.distance[u]==entry.first+1) weighted_tight+=b;
        }
        // r=last+1 whenever last<H. Bucket expansion requires r<H.
        for (unsigned i=0;i<entry.size;++i)
            if (entry.last[i]+1<max_hops) weighted_expansions+=out.degree(v);
    }
    if (records!=work.affected_targets || weighted_indegree!=work.boundary_scans ||
        weighted_tight!=work.support_scans || weighted_expansions!=work.repair_scans)
        throw std::runtime_error("Direct-Rank weighted counts differ from support-repair visits");
    if (old_pairs<records || old_boundary<weighted_indegree || old_inside<weighted_expansions)
        throw std::runtime_error("subtree coverage smaller than affected set");
    std::cout<<label<<'\t'<<source<<'\t'<<table.rows.size()<<'\t'<<old_pairs<<'\t'<<records
        <<'\t'<<old_boundary<<'\t'<<work.boundary_scans<<'\t'<<old_inside<<'\t'<<work.repair_scans
        <<'\t'<<work.support_scans<<'\t'<<work.ball_edges<<'\t'<<work.support_resets
        <<'\t'<<load_ns<<'\t'<<work.row_init_ns<<'\t'<<work.dag_ns<<'\t'<<work.affected_repair_ns<<'\n';
}
}

int main(int argc,char** argv) {
    if (argc<6) throw std::invalid_argument("subtree_diagnostic LABEL {file|layered} N PATH_OR_PATTERN SOURCE...");
    const auto start=std::chrono::steady_clock::now();
    const auto graph=std::string(argv[2])=="layered" ? failure_reach::layered(std::stoul(argv[3]),argv[4]) :
                                             failure_reach::Graph::load(std::stoul(argv[3]),argv[4]);
    const auto load_ns=std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-start).count();
    std::cout<<"graph\tsource\treached\tsubtree_candidate_pairs\tsupport_affected_pairs\tsubtree_boundary_scans\t"
        "support_boundary_scans\tsubtree_expand_scans\tsupport_expand_scans\tsupport_dag_scans\t"
        "ball_edges\tsupport_resets\tshared_graph_load_ns\tsupport_row_init_ns\tsupport_dag_ns\tsupport_affected_repair_ns\n";
    for (int i=5;i<argc;++i) diagnose(graph,std::stoul(argv[i]),argv[1],load_ns);
}
