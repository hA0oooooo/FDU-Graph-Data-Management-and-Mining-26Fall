#include "../src/failure_reachability/block_directory.hpp"

#include <iostream>

using namespace failure_reach;

std::vector<int> delete_bfs(const Graph& graph, Node root, Edge failed) {
    std::vector<int> distance(graph.n, -1);
    std::vector<Node> queue{root};
    distance[root]=0;
    const auto& out=graph.side[1];
    for (size_t i=0; i<queue.size(); ++i) {
        Node u=queue[i];
        for (Edge e=out.offsets[u]; e<out.offsets[u+1]; ++e) {
            Node v=out.neighbors[e];
            if (e==failed || distance[v]>=0) continue;
            distance[v]=distance[u]+1;
            queue.push_back(v);
        }
    }
    return distance;
}

template<unsigned Width>
size_t check(const Graph& graph, const RankRow& original, const std::vector<Node>& targets,
             const std::vector<Edge>& failures) {
    BlockDirectory<Width> index(original);
    size_t checked=0;
    for (Node t=0; t<graph.n; ++t) {
        const auto* before=original.lookup(t);
        const auto* after=index.lookup(t);
        assert((before==nullptr)==(after==nullptr));
        if (before) {
            assert(before->first==after->first && before->size==after->size);
            assert(before->edges==after->edges && before->last==after->last);
        }
    }
    const auto& adj=graph.side[1];
    for (Edge failed : failures) {
        const Node from=std::upper_bound(adj.offsets.begin(),adj.offsets.end(),failed)-adj.offsets.begin()-1;
        const Node to=adj.neighbors[failed];
        auto truth=delete_bfs(graph,original.source,failed);
        for (Node target : targets) for (int k=0; k<=original.cap; ++k) {
            Query q{original.source,target,k,from,to,failed};
            const bool expected=truth[target]>=0 && truth[target]<=k;
            assert(index.allows(q)==expected);
            assert(original.allows(q)==expected);
            ++checked;
        }
    }

    Query invalid{original.source,original.source,original.cap+1,0,0,0};
    for (int test=0; test<4; ++test) {
        if (test==1) { invalid.k=0; invalid.t=graph.n; }
        if (test==2) { invalid.t=original.source; invalid.failed=adj.neighbors.size(); }
        if (test==3) { invalid.failed=0; invalid.s=graph.n; }
        bool caught=false;
        try { (void)index.allows(invalid); }
        catch (const std::out_of_range&) { caught=true; }
        assert(caught);
    }
    return checked;
}

int main() {
    std::vector<std::pair<Node,Node>> arcs;
    for (Node v=1; v<=220; ++v) arcs.emplace_back(0,v);
    for (Node v: {255,256,257,1023,1024,1025,16383,16384,16385,65535,65536,65537})
        arcs.emplace_back(0,v);
    arcs.emplace_back(220,65531);
    arcs.emplace_back(65536,65537);
    Graph sparse_graph(66000,arcs);
    RankBuilder sparse(sparse_graph);
    auto sparse_row=sparse.build(0,6);
    assert(sparse_row.packed.rows.empty());
    const std::vector<Node> targets{0,1,5,63,64,65,127,128,129,219,220,221,254,255,256,257,258,1022,
        1023,1024,1025,1026,16382,16383,16384,16385,16386,65530,65531,65534,65535,65536,65537,
        65538,65999};
    const std::vector<Edge> failures{0,62,63,64,217,218,219,220,224,230,231,232,233};
    size_t checked=check<256>(sparse_graph,sparse_row,targets,failures)
                 +check<1024>(sparse_graph,sparse_row,targets,failures);

    arcs.clear();
    for (Node v=1; v<129; ++v) arcs.emplace_back(0,v);
    Graph dense_graph(129,arcs);
    RankBuilder dense(dense_graph);
    auto dense_row=dense.build(0,2);
    assert(!dense_row.packed.rows.empty());
    checked+=check<256>(dense_graph,dense_row,{0,63,64,65,127,128},{0,62,63,64,126,127});
    checked+=check<1024>(dense_graph,dense_row,{0,63,64,65,127,128},{0,62,63,64,126,127});
    std::cout<<checked<<" exact boundary queries and all target ranks checked\n";
}
