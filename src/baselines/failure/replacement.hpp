#pragma once

#include "../../failure_reachability/algorithm.hpp"

namespace fault_baseline {

using failure_reach::Edge;
using failure_reach::Graph;
using failure_reach::Node;
using failure_reach::Query;
using failure_reach::Tree;
using failure_reach::max_hops;

using Depth = uint8_t;
constexpr Depth infinity = max_hops + 1;
constexpr Node absent = UINT32_MAX;

inline Depth checked_hops(int cap) {
    if (cap < 0 || cap > max_hops) throw std::out_of_range("invalid repair hop limit");
    return Depth(cap);
}

struct ReplacementRow {
    Node parent;
    Edge incoming;
    Depth original;
    std::array<Depth,max_hops> failed;
};

// The only faults that can change a distance are the arcs on its original witness.
struct ReplacementTable {
    std::vector<Node> rank;
    std::vector<ReplacementRow> rows;

    bool allows(const Query& q) const {
        Node r=rank[q.t];
        if (r==absent || rows[r].original>q.k) return false;
        const auto& answer=rows[r];
        while (rows[r].original) {
            const auto& step=rows[r];
            if (step.incoming==q.failed) return answer.failed[step.original-1]<=q.k;
            r=step.parent;
        }
        return true;
    }

    size_t bytes() const {
        return rank.capacity()*sizeof(Node)+rows.capacity()*sizeof(ReplacementRow);
    }
};

struct RootedBall {
    const Graph& graph;
    Node root;
    Depth cap;
    Tree tree;
    ReplacementTable index;
    std::vector<std::vector<Node>> children;
    std::vector<Node> first, end, preorder;

    RootedBall(const Graph& g,Node s,int limit=max_hops)
        :graph(g),root(s),cap(checked_hops(limit)),tree(g,s,cap) {
        index.rank.assign(g.n,absent);
        index.rows.reserve(tree.queue.size());
        for (Node v:tree.queue) {
            auto d=Depth(tree.distance[v]);
            Node rank=index.rows.size();
            index.rank[v]=rank;
            ReplacementRow row{index.rank[tree.parent[v]],tree.link[v],d,{}};
            row.failed.fill(d);
            index.rows.push_back(row);
        }
        const size_t size=tree.queue.size();
        children.resize(size);
        first.resize(size);
        end.assign(size,1);
        for (Node v:tree.queue) if (v!=root) children[index.rank[tree.parent[v]]].push_back(v);
        for (size_t i=size;i-- > 1;) end[index.rows[i].parent]+=end[i];
        std::vector<Node> stack{root};
        preorder.reserve(size);
        while (!stack.empty()) {
            Node v=stack.back();
            stack.pop_back();
            Node r=index.rank[v];
            first[r]=preorder.size();
            end[r]+=first[r];
            preorder.push_back(v);
            for (auto it=children[r].rbegin();it!=children[r].rend();++it) stack.push_back(*it);
        }
    }

    bool contains(Node ancestor,Node v) const {
        const Node r=index.rank[ancestor], t=index.rank[v];
        return t!=absent && first[r]<=first[t] && first[t]<end[r];
    }

    void put(Node target,Node child,Depth value) {
        index.rows[index.rank[target]].failed[tree.distance[child]-1]=value;
    }
};

struct ShortArc { Node from,to; Edge id; };
struct Entry { Node vertex; Depth distance; };
struct ShortProblem {
    std::vector<Entry> nodes;
    std::vector<ShortArc> arcs;
};

// Balanced separation and boundary weights from Chechik–Magen. The separator
// path is at most six hops, so its failures use the exact near-path case.
class ShortSeparatorSSRP {
    RootedBall ball;
    std::vector<Node> position, marked;
    std::vector<uint8_t> solved;
    Node epoch=0;

    void exclude_path_arc(const ShortProblem& problem,const std::vector<Node>& offsets,Node head) {
        if (solved[head]) return;
        solved[head]=true;
        const Edge failed=ball.tree.link[head];
        std::array<std::vector<Node>,max_hops+1> buckets;
        std::vector<Depth> distances;
        distances.reserve(problem.nodes.size());
        for (const auto& node:problem.nodes) {
            if (node.distance<infinity) buckets[node.distance].push_back(distances.size());
            distances.push_back(node.distance);
        }
        for (Depth d=0;d<max_hops;++d) {
            for (Node u:buckets[d]) {
                if (distances[u]!=d) continue;
                for (auto a=offsets[u];a<offsets[u+1];++a) {
                    const auto& arc=problem.arcs[a];
                    if (arc.id==failed) continue;
                    const Node v=position[arc.to];
                    if (distances[v]<=d+1) continue;
                    distances[v]=d+1;
                    buckets[d+1].push_back(v);
                }
            }
        }
        for (size_t i=0;i<problem.nodes.size();++i) {
            Node v=problem.nodes[i].vertex;
            if (ball.contains(head,v)) ball.put(v,head,distances[i]);
        }
    }

    void solve(ShortProblem problem) {
        const Node count=problem.nodes.size();
        if (count<=1) return;
        const Node component=++epoch, root=problem.nodes.front().vertex;
        for (Node i=0;i<count;++i) {
            Node v=problem.nodes[i].vertex;
            marked[v]=component;
            position[v]=i;
        }
        std::vector<Node> offsets(count+1);
        for (auto& a:problem.arcs) ++offsets[position[a.from]+1];
        std::partial_sum(offsets.begin(),offsets.end(),offsets.begin());
        if (count<=6) {
            for (Node i=1;i<count;++i) exclude_path_arc(problem,offsets,problem.nodes[i].vertex);
            return;
        }

        std::vector<Node> size(count,1);
        for (Node i=count;i-- >1;) size[position[ball.tree.parent[problem.nodes[i].vertex]]]+=size[i];

        Node separator=root;
        for (;;) {
            Node heavy=absent;
            for (Node v:ball.children[ball.index.rank[separator]])
                if (marked[v]==component && size[position[v]]>count/2) heavy=v;
            if (heavy==absent) break;
            separator=heavy;
        }
        for (Node v=separator;v!=root;v=ball.tree.parent[v]) exclude_path_arc(problem,offsets,v);

        std::vector<uint8_t> side(count,1);
        side[position[separator]]=3;
        const Node target=count/3;
        Node taken=0;
        for (Node v:ball.children[ball.index.rank[separator]]) {
            if (marked[v]!=component || size[position[v]]<target) continue;
            side[position[v]]=2;
            taken=size[position[v]];
            break;
        }
        if (!taken) {
            for (Node v:ball.children[ball.index.rank[separator]]) {
                if (marked[v]!=component) continue;
                side[position[v]]=2;
                taken+=size[position[v]];
                if (taken>=target) break;
            }
        }
        assert(taken && taken+1<count);

        for (Node i=1;i<count;++i) {
            Node v=problem.nodes[i].vertex, p=ball.tree.parent[v];
            if (p!=separator && side[position[p]]==2) side[i]=2;
        }
        ShortProblem left,right;
        std::vector<Entry> entries=problem.nodes;
        entries[position[separator]].distance=ball.tree.distance[separator];
        for (const auto& a:problem.arcs) {
            const Node u=position[a.from], v=position[a.to];
            if (side[u]&side[v]&1) left.arcs.push_back(a);
            if (side[u]&side[v]&2) right.arcs.push_back(a);
            if (!(side[u]&side[v])) {
                // An unaffected tree prefix outside the child supplies its last entrance.
                auto distance=Depth(ball.tree.distance[a.from]+1);
                entries[v].distance=std::min(entries[v].distance,distance);
            }
        }
        for (Node i=0;i<count;++i) {
            if (side[i]&1) left.nodes.push_back(entries[i]);
            if (side[i]&2) right.nodes.push_back(entries[i]);
        }
        solve(std::move(left));
        solve(std::move(right));
    }

public:
    ShortSeparatorSSRP(const Graph& g,Node source):ball(g,source),position(g.n),marked(g.n),solved(g.n) {}

    ReplacementTable build(std::vector<Node>* reached=nullptr) {
        ShortProblem whole;
        const auto& out=ball.graph.side[1];
        whole.nodes.reserve(ball.tree.queue.size());
        for (Node v:ball.tree.queue) {
            whole.nodes.push_back({v,v==ball.root ? Depth(0) : infinity});
            if (ball.tree.distance[v]==max_hops) continue;
            for (Edge e=out.offsets[v];e<out.offsets[v+1];++e) {
                Node to=out.neighbors[e];
                if (ball.index.rank[to]!=absent) whole.arcs.push_back({v,to,e});
            }
        }
        solve(std::move(whole));
        if (reached) *reached=std::move(ball.tree.queue);
        return std::move(ball.index);
    }
};

// On a short witness every failed tail is near the target. Demetrescu et al.'s
// link query combines a tail-avoiding path and a prefix followed by a suffix
// avoiding its first edge.
class NearTailDSO {
    struct Walk { Edge first; Depth distance; };
    struct State { Node vertex; Walk walk; };

    RootedBall ball;
    std::vector<Depth> without_tail;
    std::vector<Node> last_seen;
    std::vector<std::array<Walk,2>> suffix;
    Node epoch=0;

    void exclude_vertex(Node tail) {
        const Node r=ball.index.rank[tail];
        const auto& in=ball.graph.side[0];
        const auto& out=ball.graph.side[1];
        std::array<std::vector<Node>,max_hops+1> buckets;
        for (Node at=ball.first[r];at<ball.end[r];++at) {
            Node v=ball.preorder[at];
            Depth distance=infinity;
            if (v!=tail) {
                for (auto i=in.offsets[v];i<in.offsets[v+1];++i) {
                    Node u=in.neighbors[i];
                    int d=ball.tree.distance[u];
                    if (d>=0 && !ball.contains(tail,u)) distance=std::min(distance,Depth(d+1));
                }
            }
            without_tail[ball.index.rank[v]]=distance;
            if (distance<infinity) buckets[distance].push_back(v);
        }
        for (Depth d=0;d<max_hops;++d) {
            for (Node u:buckets[d]) {
                if (without_tail[ball.index.rank[u]]!=d) continue;
                for (auto i=out.offsets[u];i<out.offsets[u+1];++i) {
                    Node v=out.neighbors[i];
                    if (v==tail || !ball.contains(tail,v)) continue;
                    Depth& old=without_tail[ball.index.rank[v]];
                    if (old<=d+1) continue;
                    old=d+1;
                    buckets[d+1].push_back(v);
                }
            }
        }
    }

    void first_edge_distances(Node start) {
        const auto& out=ball.graph.side[1];
        const unsigned cap=max_hops-ball.tree.distance[start];
        std::vector<State> queue;
        ++epoch;
        auto push=[&](Node v,Walk path) {
            // A suffix that leaves this subtree can use the unaffected tree
            // prefix to its last outside vertex. The tail-excluding term
            // already considers that path at equal or lower cost.
            if (v==start || !ball.contains(start,v)) return;
            const Node r=ball.index.rank[v];
            assert(r!=absent);
            if (last_seen[r]!=epoch) {
                last_seen[r]=epoch;
                suffix[r]={path,Walk{absent,infinity}};
            } else {
                auto& best=suffix[r];
                if (best[1].distance<infinity || best[0].first==path.first) return;
                best[1]=path;
            }
            queue.push_back({v,path});
        };
        for (Edge e=out.offsets[start];e<out.offsets[start+1];++e) push(out.neighbors[e],{e,1});
        for (size_t i=0;i<queue.size();++i) {
            const auto state=queue[i];
            if (state.walk.distance==cap) break;
            for (auto e=out.offsets[state.vertex];e<out.offsets[state.vertex+1];++e)
                push(out.neighbors[e],{state.walk.first,Depth(state.walk.distance+1)});
        }
    }

public:
    NearTailDSO(const Graph& g,Node source):ball(g,source),without_tail(ball.tree.queue.size()),
        last_seen(ball.tree.queue.size()),suffix(ball.tree.queue.size()) {}

    ReplacementTable build(std::vector<Node>* reached=nullptr) {
        for (Node tail:ball.tree.queue) {
            const auto& children=ball.children[ball.index.rank[tail]];
            bool needed=std::any_of(children.begin(),children.end(),[&](Node v){return !ball.tree.alternate[v];});
            if (!needed) continue;
            exclude_vertex(tail);
            bool suffix_ready=false;
            for (Node child:children) {
                if (ball.tree.alternate[child]) continue;
                Node rank=ball.index.rank[child];
                for (Node i=ball.first[rank];i<ball.end[rank];++i) {
                    const Node t=ball.preorder[i], tr=ball.index.rank[t];
                    const Depth avoid=without_tail[tr];
                    if (avoid==ball.tree.distance[t]) continue;
                    if (!suffix_ready) {
                        first_edge_distances(tail);
                        suffix_ready=true;
                    }
                    Depth distance=infinity;
                    if (last_seen[tr]==epoch) {
                        const auto& paths=suffix[tr];
                        const auto& path=paths[paths[0].first==ball.tree.link[child]];
                        distance=std::min<unsigned>(infinity,ball.tree.distance[tail]+path.distance);
                    }
                    ball.put(t,child,std::min(avoid,distance));
                }
            }
        }
        if (reached) *reached=std::move(ball.tree.queue);
        return std::move(ball.index);
    }
};

}
