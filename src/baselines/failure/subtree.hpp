#pragma once

#include "replacement.hpp"

namespace fault_baseline {

class SubtreeSSRP {
    RootedBall ball;

public:
    SubtreeSSRP(const Graph& graph, Node source):ball(graph,source) {}

    ReplacementTable build(std::vector<Node>* reached=nullptr) {
        const auto& incoming=ball.graph.side[0];
        const auto& outgoing=ball.graph.side[1];
        auto& index=ball.index;
        std::vector<Depth> distance(index.rows.size(),infinity);
        std::array<std::vector<Node>,max_hops+1> buckets;

        for (Node head:ball.tree.queue) {
            // An alternate shortest predecessor bypasses this failed edge at the
            // original distance to head, and its tree suffix serves each descendant.
            if (head==ball.root || ball.tree.alternate[head]) continue;

            const Node root=index.rank[head];
            const Node begin=ball.first[root];
            const Node end=ball.end[root];
            const Node parent=ball.tree.parent[head];

            // The last arc entering the subtree gives a complete set of boundary
            // seeds. An outside vertex has an unaffected original tree path.
            for (Node i=begin;i<end;++i) {
                const Node target=ball.preorder[i];
                const Node rank=index.rank[target];
                Depth best=infinity;
                bool removed=false;
                for (auto e=incoming.offsets[target];e<incoming.offsets[target+1];++e) {
                    const Node from=incoming.neighbors[e];
                    const Node outside=index.rank[from];
                    if (outside==absent || (begin<=ball.first[outside] && ball.first[outside]<end))
                        continue;
                    if (!removed && target==head && from==parent) {
                        removed=true;
                        continue;
                    }
                    best=std::min(best,Depth(index.rows[outside].original+1));
                }
                distance[rank]=best;
                if (best<infinity) buckets[best].push_back(target);
            }

            // Repair only this subtree. Deletion cannot bring an outside-ball
            // vertex into the hop limit, and a depth-H result need not expand.
            for (Depth depth=1;depth<max_hops;++depth) {
                for (Node from:buckets[depth]) {
                    if (distance[index.rank[from]]!=depth) continue;
                    for (Edge e=outgoing.offsets[from];e<outgoing.offsets[from+1];++e) {
                        const Node target=outgoing.neighbors[e];
                        const Node rank=index.rank[target];
                        if (rank==absent || ball.first[rank]<begin || ball.first[rank]>=end)
                            continue;
                        if (distance[rank]<=depth+1) continue;
                        distance[rank]=depth+1;
                        buckets[depth+1].push_back(target);
                    }
                }
                buckets[depth].clear();
            }
            buckets[max_hops].clear();

            const unsigned failed_slot=index.rows[root].original-1;
            for (Node i=begin;i<end;++i) {
                const Node rank=index.rank[ball.preorder[i]];
                index.rows[rank].failed[failed_slot]=distance[rank];
            }
        }

        if (reached) *reached=std::move(ball.tree.queue);
        return std::move(index);
    }
};

}
