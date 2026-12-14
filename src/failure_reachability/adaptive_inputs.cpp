#include "../benchmark/graph.hpp"
#include <iostream>
#include <map>
#include <random>
using namespace khop;
using Edge = uint32_t;
constexpr int H = 6;

struct Arc { Edge id; Node u, v; };
struct Case {
    Node t;
    int k;
    bool warm;
    std::vector<Arc> path;
    size_t fault;
};

// No dependence on the measured failure-query code. Each reverse layer
// adds one surviving incoming arc; a prefix shorter than dist[u] is impossible.
int deleted(const Graph& graph, const std::vector<int>& dist, Node s, Node t, Arc fault,
            std::vector<unsigned>& seen, unsigned stamp) {
    const auto& in = graph.side[0];
    std::vector<Node> queue{t};
    seen[t] = stamp;
    size_t at = 0;
    for (int j = 1; j <= H && at < queue.size(); ++j) {
        size_t end = queue.size();
        while (at < end) {
            Node v = queue[at++];
            bool skip = v == fault.v;
            for (Edge i = in.offsets[v]; i < in.offsets[v+1]; ++i) {
                Node u = in.neighbors[i];
                if (skip && u == fault.u) { skip = false; continue; }
                if (u == s) return j;
                if (seen[u] == stamp || dist[u] + j > H) continue;
                seen[u] = stamp;
                queue.push_back(u);
            }
        }
    }
    return H+1;
}

void generate(const Graph& g, Node s, unsigned seed) {
    const auto& out = g.side[1];
    const auto& in = g.side[0];
    std::vector<int> dist(g.n,H+1);
    std::vector<Node> targets{s};
    dist[s] = 0;
    for (size_t i = 0; i < targets.size(); ++i) {
        Node u = targets[i];
        if (dist[u] == H) break;
        for (Edge e = out.offsets[u]; e < out.offsets[u+1]; ++e) {
            Node v = out.neighbors[e];
            if (dist[v] <= H) continue;
            dist[v] = dist[u]+1;
            targets.push_back(v);
        }
    }
    std::cout << "ball\t" << s << '\t' << targets.size()-1 << '\n';
    std::mt19937 rng(seed+s);
    std::vector<Case> cases;
    std::map<Edge,int> frequency;
    for (size_t i = 1; i <= 512 && i < targets.size(); ++i) {
        // First 512 positions of a uniform permutation of non-root targets.
        std::swap(targets[i], targets[std::uniform_int_distribution<size_t>(i,targets.size()-1)(rng)]);
        Node t = targets[i];
        Case row{t,std::uniform_int_distribution<int>(0,H)(rng),i%5 == 0,{},
                 std::uniform_int_distribution<size_t>(0,dist[t]-1)(rng)};
        for (Node v = t; v != s;) {
            Node u = g.n;
            int count = 0;
            for (Edge e = in.offsets[v]; e < in.offsets[v+1]; ++e) {
                Node x = in.neighbors[e];
                if (dist[x]+1 == dist[v] && std::uniform_int_distribution<int>(1,++count)(rng)==1) u=x;
            }
            if (u == g.n) throw std::logic_error("missing tight predecessor");
            auto start = out.neighbors.begin();
            Edge id = std::lower_bound(start+out.offsets[u],start+out.offsets[u+1],v)-start;
            if (id >= out.offsets[u+1] || out.neighbors[id] != v) throw std::logic_error("missing arc");
            row.path.push_back({id,u,v});
            if (!row.warm) ++frequency[id];
            v = u;
        }
        cases.push_back(std::move(row));
    }
    std::vector<std::pair<int,Edge>> order;
    for (auto [e,n] : frequency) order.emplace_back(-n,e);
    std::sort(order.begin(),order.end());
    std::vector<unsigned> seen(g.n);
    unsigned stamp = 0;
    for (const auto& row : cases) {
        auto emit = [&](const char* kind, Arc arc, int k) {
            int r = deleted(g,dist,s,row.t,arc,seen,++stamp);
            if (r < dist[row.t]) throw std::logic_error("deletion shortened path");
            std::cout << kind << '\t' << s << '\t' << row.t << '\t' << k << '\t'
                      << arc.id << '\t' << arc.u << '\t' << arc.v << '\t' << dist[row.t] << '\t' << r << '\n';
        };
        emit(row.warm ? "warm" : "sample",row.path[row.fault],row.k);
        if (row.warm) continue;
        for (size_t i = 0; i < std::min<size_t>(2,order.size()); ++i)
            for (Arc arc : row.path)
                if (arc.id == order[i].second) emit(i == 0 ? "first" : "second",arc,H);
    }
}

int main(int argc, char** argv) {
    if (argc < 5) return 1;
    auto graph = Graph::load(std::stoul(argv[1]),argv[2]);
    for (int i = 4; i < argc; ++i) generate(graph,std::stoul(argv[i]),std::stoul(argv[3]));
}
