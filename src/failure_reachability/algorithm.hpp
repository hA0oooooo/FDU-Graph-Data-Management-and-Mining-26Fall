#pragma once

#include "../benchmark/graph.hpp"
#include <cassert>

namespace failure_reach {
using khop::Node;
using khop::Count;
using khop::Graph;
using Edge = uint32_t;
constexpr int max_hops = 6;
constexpr uint8_t unreachable = 255;

struct Certificate {
    std::array<Edge,max_hops> edges{};
    uint8_t size = unreachable;
    bool has(Edge e) const {
        return size != unreachable && std::find(edges.begin(),edges.begin()+size,e) != edges.begin()+size;
    }
    bool allows(Edge failed) const { return size != unreachable && !has(failed); }
    void add(Edge e) {
        assert(size < max_hops);
        edges[size++] = e;
    }
};

struct Table {
    Node n;
    std::vector<Certificate> rows;
    Count scans = 0;
    Count changed = 0;
    Table(Node nodes, int k): n(nodes), rows(size_t(nodes)*(k+1)) {}
    Certificate& at(Node v,int k) { return rows[size_t(k)*n+v]; }
    const Certificate& at(Node v,int k) const { return rows[size_t(k)*n+v]; }
    void reach(Node v,int first,int last) {
        for (int k = first; k <= last; ++k) at(v,k).size = 0;
    }
    void invalidate(Node v,Edge failure,int first,int last) {
        for (int k = first; k <= last; ++k) at(v,k).add(failure);
    }
    bool allows(Node v,Edge failure,int k) const { return at(v,k).allows(failure); }
};

inline void merge(Certificate& into, const Certificate& predecessor, Edge edge) {
    if (into.size == unreachable) {
        into = predecessor;
        if (!into.has(edge)) into.add(edge);
        return;
    }
    uint8_t count = 0;
    for (uint8_t i = 0; i < into.size; ++i) {
        Edge old = into.edges[i];
        if (old == edge || predecessor.has(old)) into.edges[count++] = old;
    }
    into.size = count;
}

enum Propagation { SWEEP, CHANGES, SKIP_EMPTY };
inline Table propagate(const Graph& g, Node s, int cap, Propagation method) {
    Table table(g.n,cap);
    table.at(s,0).size = 0;
    const auto& adj = g.side[1];
    std::vector<Node> active{s}, touched;
    std::vector<uint8_t> pending(g.n);
    std::vector<Certificate> next(g.n);
    for (int k = 1; k <= cap; ++k) {
        auto prev = table.rows.begin()+size_t(k-1)*g.n;
        auto curr = prev+g.n;
        std::copy(prev,curr,curr);
        if (method == SWEEP) {
            for (Node u = 0; u < g.n; ++u) {
                if (prev[u].size == unreachable) continue;
                for (Edge e = adj.offsets[u]; e < adj.offsets[u+1]; ++e) {
                    merge(curr[adj.neighbors[e]],prev[u],e);
                    ++table.scans;
                }
            }
            continue;
        }

        for (Node u : active) {
            for (Edge e = adj.offsets[u]; e < adj.offsets[u+1]; ++e) {
                Node v = adj.neighbors[e];
                ++table.scans;
                if (method == SKIP_EMPTY && curr[v].size == 0) continue;
                if (pending[v] != k) {
                    pending[v] = k;
                    touched.push_back(v);
                    next[v] = curr[v];
                }
                merge(next[v],prev[u],e);
            }
        }
        active.clear();
        for (Node v : touched) {
            // A previously reachable certificate can only shrink.
            if (curr[v].size == next[v].size) continue;
            curr[v] = next[v];
            active.push_back(v);
        }
        table.changed += active.size();
        touched.clear();
    }
    return table;
}

struct Tree {
    const Graph& g;
    std::vector<int> distance;
    std::vector<Node> parent, queue;
    std::vector<Edge> link;
    std::vector<uint8_t> alternate;
    Count scans = 0;

    Tree(const Graph& graph,Node source,int cap,bool reverse_order=false)
        :g(graph),distance(g.n,-1),parent(g.n),link(g.n),alternate(g.n) {
        queue.push_back(source);
        distance[source] = 0;
        parent[source] = source;
        const auto& adj = g.side[1];
        for (size_t j = 0; j < queue.size(); ++j) {
            Node u = queue[j];
            if (distance[u] == cap) break;
            for (Edge i = adj.offsets[u]; i < adj.offsets[u+1]; ++i) {
                Edge e = reverse_order ? adj.offsets[u+1] - 1 - (i - adj.offsets[u]) : i;
                Node v = adj.neighbors[e];
                ++scans;
                if (distance[v] < 0) {
                    distance[v] = distance[u]+1;
                    parent[v] = u;
                    link[v] = e;
                    queue.push_back(v);
                } else if (distance[v] == distance[u]+1) {
                    alternate[v] = 1;
                }
            }
        }
    }

    bool witness_survives(Node v, Edge failed) const {
        while (distance[v] > 0) {
            if (failed == link[v]) return false;
            v = parent[v];
        }
        return true;
    }
};

template<class Output = Table>
inline Output repair(const Graph& g, const Tree& tree, int cap) {
    const auto& in = g.side[0];
    const auto& out = g.side[1];
    Output table(g.n,cap);
    const Node absent = g.n;
    std::vector<Node> child(g.n,absent), sibling(g.n,absent), subtree;
    std::vector<Node> affected(g.n,absent);
    std::vector<int> distance(g.n);
    std::array<std::vector<Node>,max_hops+1> ready;
    for (Node v : tree.queue) {
        table.reach(v,tree.distance[v],cap);
        if (v == tree.parent[v]) continue;
        sibling[v] = child[tree.parent[v]];
        child[tree.parent[v]] = v;
    }
    table.scans += tree.scans;

    for (Node root : tree.queue) {
        if (tree.parent[root] == root || tree.alternate[root]) continue;
        subtree.assign(1,root);
        for (size_t i = 0; i < subtree.size(); ++i) {
            Node v = subtree[i];
            affected[v] = root;
            for (Node c = child[v]; c != absent; c = sibling[c]) subtree.push_back(c);
        }
        for (Node v : subtree) {
            int best = cap+1;
            for (auto i = in.offsets[v]; i < in.offsets[v+1]; ++i) {
                const Node u = in.neighbors[i];
                ++table.scans;
                if (affected[u] == root || tree.distance[u] < 0) continue;
                if (v == root && u == tree.parent[root]) continue;
                best = std::min(best,tree.distance[u]+1);
            }
            distance[v] = best;
            if (best <= cap) ready[best].push_back(v);
        }
        for (int d = 1; d <= cap; ++d) {
            if (d < cap) {
                for (Node u : ready[d]) {
                    if (distance[u] != d) continue;
                    for (Edge e = out.offsets[u]; e < out.offsets[u+1]; ++e) {
                        Node v = out.neighbors[e];
                        ++table.scans;
                        if (affected[v] == root && d+1 < distance[v]) {
                            distance[v] = d+1;
                            ready[d+1].push_back(v);
                        }
                    }
                }
            }
            ready[d].clear();
        }
        for (Node v : subtree) {
            if (tree.distance[v] < distance[v])
                table.invalidate(v,tree.link[root],tree.distance[v],distance[v]-1);
        }
    }
    return table;
}

struct Query { Node s,t; int k; Node u,v; Edge failed; };

class Search {
    const Graph& g;
    std::array<std::vector<uint32_t>,2> seen;
    std::array<std::vector<Node>,2> frontier;
    std::vector<Node> next;
    uint32_t epoch = 0;

public:
    explicit Search(const Graph& graph):g(graph) {
        for (auto& side : seen) side.resize(g.n);
    }
    size_t bytes() const {
        size_t total = sizeof(*this);
        for (size_t i=0;i<seen.size();++i)
            total += seen[i].capacity()*sizeof(uint32_t)+frontier[i].capacity()*sizeof(Node);
        return total+next.capacity()*sizeof(Node);
    }

    bool run(const Query& q,bool bidirectional) {
        if (q.s == q.t) return true;
        if (++epoch == 0) {
            for (auto& side : seen) std::fill(side.begin(),side.end(),0);
            ++epoch;
        }
        frontier[0].assign(1,q.t);
        frontier[1].assign(1,q.s);
        seen[0][q.t] = seen[1][q.s] = epoch;
        Count work[2] = {g.side[0].degree(q.t),g.side[1].degree(q.s)};
        for (int d = 0; d < q.k; ++d) {
            int direction = bidirectional && work[0] < work[1] ? 0 : 1;
            if (!work[direction]) return false;
            const auto& adj = g.side[direction];
            next.clear();
            work[direction] = 0;

            for (Node u : frontier[direction]) {
                // Incoming CSR stores tails only. Parallel copies are interchangeable
                // for Boolean reachability, so suppress exactly one matching arc.
                bool skip_incoming = !direction && u == q.v;
                for (Edge e = adj.offsets[u]; e < adj.offsets[u+1]; ++e) {
                    Node v = adj.neighbors[e];
                    if (direction && e == q.failed) continue;
                    if (skip_incoming && v == q.u) {
                        skip_incoming = false;
                        continue;
                    }
                    if (seen[1-direction][v] == epoch) return true;
                    if (seen[direction][v] == epoch) continue;
                    seen[direction][v] = epoch;
                    next.push_back(v);
                    work[direction] += adj.degree(v);
                }
            }
            frontier[direction].swap(next);
        }
        return false;
    }
};

inline bool equal(const Table& a,const Table& b) {
    for (size_t i = 0; i < a.rows.size(); ++i) {
        const auto& one = a.rows[i];
        const auto& two = b.rows[i];
        if (one.size != two.size) return false;
        if (!one.size || one.size == unreachable) continue;
        for (int j = 0; j < one.size; ++j) if (!two.has(one.edges[j])) return false;
    }
    return true;
}
}
