#include "../benchmark/graph.hpp"

#include <filesystem>
#include <iostream>
#include <map>
#include <queue>
#include <random>
#include <set>
#include <tuple>

namespace {
using khop::Graph;
using khop::Node;
using Edge = uint32_t;
constexpr int cap = 6;
constexpr uint8_t unreachable = 255;
constexpr Edge no_failure = std::numeric_limits<Edge>::max();

class Ball {
public:
    std::vector<uint8_t> depth;
    std::vector<Node> reached;

    explicit Ball(Node n) : depth(n, unreachable) {}

    void fill(const Graph& graph, Node source, Edge failed,
              std::vector<Edge>* parent = nullptr, std::vector<uint8_t>* alternate = nullptr) {
        for (Node node : reached) depth[node] = unreachable;
        reached.assign(1, source);
        depth[source] = 0;
        const auto& out = graph.side[1];
        for (size_t i = 0; i < reached.size(); ++i) {
            Node u = reached[i];
            if (depth[u] == cap) break;
            for (Edge e = out.offsets[u]; e < out.offsets[u+1]; ++e) {
                if (e == failed) continue;
                Node v = out.neighbors[e];
                if (depth[v] == unreachable) {
                    depth[v] = depth[u]+1;
                    reached.push_back(v);
                    if (parent) (*parent)[v] = e;
                    if (alternate) (*alternate)[v] = 0;
                } else if (alternate && depth[v] == depth[u]+1) {
                    (*alternate)[v] = 1;
                }
            }
        }
    }
};

Node from_edge(const Graph& graph, Edge edge) {
    const auto& offsets = graph.side[1].offsets;
    return Node(std::upper_bound(offsets.begin(), offsets.end(), edge)-offsets.begin()-1);
}

struct Fault {
    Node source, target;
    Edge edge;
    uint8_t k, distance, after, position;
};

struct Exchange {
    Fault a, b;
    uint8_t control_a, control_b;
};

using Stratum = std::array<int,3>;

Stratum stratum(const Fault& fault) {
    return {fault.distance,fault.k,fault.position};
}

std::vector<Fault> find_flips(const Graph& graph, Node source, const Ball& original,
                             const std::vector<Edge>& parent, const std::vector<uint8_t>& alternate,
                             Ball& deletion, size_t& searched_edges, size_t& eligible_targets) {
    std::vector<std::pair<Edge,Node>> tests;
    for (Node target : original.reached) {
        for (Node v = target; v != source;) {
            Edge edge = parent[v];
            // Another tight predecessor preserves the old distance to v,
            // and its tree suffix preserves the distance to every descendant.
            if (!alternate[v]) tests.emplace_back(edge,target);
            v = from_edge(graph,edge);
        }
    }
    std::sort(tests.begin(), tests.end());
    std::vector<Fault> faults;
    std::set<std::pair<Node,uint8_t>> targets;
    for (size_t i = 0; i < tests.size();) {
        Edge failed = tests[i].first;
        deletion.fill(graph,source,failed);
        ++searched_edges;
        const uint8_t position = original.depth[graph.side[1].neighbors[failed]];
        do {
            const Node target = tests[i++].second;
            for (int k = original.depth[target]; k <= cap && k < deletion.depth[target]; ++k) {
                faults.push_back({source,target,failed,uint8_t(k),original.depth[target],
                                  deletion.depth[target],position});
                targets.emplace(target,uint8_t(k));
            }
        } while (i < tests.size() && tests[i].first == failed);
    }
    eligible_targets = targets.size();
    return faults;
}

std::vector<Exchange> match_flips(std::vector<Fault>& faults, std::mt19937& rng) {
    std::map<Stratum,std::set<Edge>> eligible;
    for (const auto& f : faults) eligible[stratum(f)].insert(f.edge);
    std::shuffle(faults.begin(),faults.end(),rng);
    std::set<std::pair<Node,uint8_t>> selected;
    std::map<Stratum,std::map<Edge,std::vector<Fault>>> buckets;
    for (const auto& f : faults) {
        if (eligible.at(stratum(f)).size() < 2) continue;
        if (selected.emplace(f.target,f.k).second) buckets[stratum(f)][f.edge].push_back(f);
    }

    std::vector<Exchange> exchanges;
    for (auto& [label, lists] : buckets) {
        static_cast<void>(label);
        std::priority_queue<std::pair<size_t,Edge>> active;
        for (const auto& [edge, values] : lists) active.emplace(values.size(),edge);
        while (active.size() > 1) {
            const auto e_a = active.top().second;
            active.pop();
            const auto e_b = active.top().second;
            active.pop();
            auto take = [&](Edge e) {
                auto& list = lists.at(e);
                Fault f = list.back();
                list.pop_back();
                if (!list.empty()) active.emplace(list.size(),e);
                return f;
            };
            exchanges.push_back({take(e_a),take(e_b),unreachable,unreachable});
        }
    }
    return exchanges;
}

struct Request {
    Node source, target;
    Edge edge;
    uint8_t k, before, after;
};

Request row(const Fault& owner, const Fault& target, uint8_t after) {
    return {owner.source,target.target,owner.edge,owner.k,target.distance,after};
}

void check_controls(const Graph& graph, std::vector<Exchange>& exchanges, Ball& deletion) {
    std::map<std::pair<Node,Edge>,std::vector<std::pair<Node,uint8_t*>>> tasks;
    for (auto& p : exchanges) {
        tasks[{p.a.source,p.a.edge}].emplace_back(p.b.target,&p.control_a);
        tasks[{p.a.source,p.b.edge}].emplace_back(p.a.target,&p.control_b);
    }
    for (const auto& [key, requests] : tasks) {
        deletion.fill(graph,key.first,key.second);
        for (auto [target, result] : requests) *result = deletion.depth[target];
    }
    for (const auto& p : exchanges) {
        if (p.control_a != p.b.distance || p.control_b != p.a.distance)
            throw std::logic_error("exchanged edge changed original distance");
    }
}

void write_flow(const Graph& graph, const std::filesystem::path& path,
                const std::vector<Request>& rows) {
    std::ofstream out(path);
    out << "source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted\n";
    for (const auto& r : rows) {
        out << r.source << '\t' << r.target << '\t' << int(r.k) << '\t' << r.edge << '\t'
            << from_edge(graph,r.edge) << '\t' << graph.side[1].neighbors[r.edge] << '\t'
            << int(r.before) << '\t' << int(r.after) << '\n';
    }
    if (!out) throw std::runtime_error("cannot save request flow");
}

void write_exchange_info(const std::filesystem::path& path, const std::vector<Exchange>& rows,
                         size_t count, const std::vector<bool>& flip) {
    std::ofstream out(path);
    out << "pair\tsource\ttarget_a\ttarget_b\tk\toriginal\tslack\tposition\tedge_a\tedge_b"
           "\tflip_after_a\tflip_after_b\tmixed_uses_flip\n";
    for (size_t i = 0; i < count; ++i) {
        const auto& p = rows[i];
        out << i << '\t' << p.a.source << '\t' << p.a.target << '\t' << p.b.target << '\t'
            << int(p.a.k) << '\t' << int(p.a.distance) << '\t' << (p.a.k-p.a.distance)
            << '\t' << int(p.a.position) << '\t' << p.a.edge << '\t' << p.b.edge
            << '\t' << int(p.a.after) << '\t' << int(p.b.after) << '\t' << flip[i] << '\n';
    }
    if (!out) throw std::runtime_error("cannot save matching metadata");
}

void build_flows(const Graph& graph, const std::vector<Node>& sources, const std::filesystem::path& out,
                 unsigned seed, size_t limit) {
    Ball original(graph.n), deletion(graph.n);
    std::vector<Edge> parent(graph.n,no_failure);
    std::vector<uint8_t> alternate(graph.n);
    std::mt19937 rng(seed);
    std::vector<Exchange> all;
    std::ofstream support(out/"support.tsv");
    support << "source\treachable\tsearched_keys\tflip_candidates\tflipping_target_thresholds"
               "\tmatched_target_thresholds\n";

    for (Node s : sources) {
        original.fill(graph,s,no_failure,&parent,&alternate);
        size_t searched = 0, targets = 0;
        auto flips = find_flips(graph,s,original,parent,alternate,deletion,searched,targets);
        auto matches = match_flips(flips,rng);
        support << s << '\t' << original.reached.size() << '\t' << searched << '\t' << flips.size()
                << '\t' << targets << '\t' << matches.size()*2 << '\n';
        all.insert(all.end(),matches.begin(),matches.end());
    }
    if (!support) throw std::runtime_error("cannot save enumeration counts");
    std::shuffle(all.begin(),all.end(),rng);
    const size_t warm_pairs = std::min<size_t>(64,all.size()/10);
    const size_t count = 2*(std::min(all.size()-warm_pairs,limit/2)/2);
    if (!count) {
        std::cout << "No usable reciprocal fault pairs\n";
        return;
    }
    all.resize(count+warm_pairs);
    check_controls(graph,all,deletion);

    std::vector<Request> zero, mixed, warm;
    std::vector<bool> flags(count);
    uint8_t flip = 0;
    for (size_t i = 0; i < all.size(); ++i) {
        const auto& p = all[i];
        if (i >= count) {
            if (i%2) {
                warm.push_back(row(p.a,p.a,p.a.after));
                warm.push_back(row(p.b,p.b,p.b.after));
            } else {
                warm.push_back(row(p.a,p.b,p.control_a));
                warm.push_back(row(p.b,p.a,p.control_b));
            }
            continue;
        }
        if (i%2==0) flip = rng()&1;
        else flip = !flip;
        flags[i] = flip;
        zero.push_back(row(p.a,p.b,p.control_a));
        zero.push_back(row(p.b,p.a,p.control_b));
        mixed.push_back(flip ? row(p.a,p.a,p.a.after) : zero[zero.size()-2]);
        mixed.push_back(flip ? row(p.b,p.b,p.b.after) : zero.back());
    }
    write_flow(graph,out/"flip-0-requests.tsv",zero);
    write_flow(graph,out/"flip-50-requests.tsv",mixed);
    write_flow(graph,out/"warm-requests.tsv",warm);
    write_exchange_info(out/"pairs.tsv",all,count,flags);
    std::stable_sort(mixed.begin(),mixed.end(),[](const auto& a,const auto& b) {
        return std::tie(a.source,a.edge) < std::tie(b.source,b.edge);
    });
    write_flow(graph,out/"flip-50-clustered-requests.tsv",mixed);
    std::cout << count*2 << " matched requests per profile, " << warm_pairs*2 << " warm queries\n";
}
}

int main(int argc,char** argv) {
    if (argc != 7) throw std::invalid_argument("showcase_faults N EDGES SOURCES SEED MAX_REQUESTS OUTPUT");
    const auto graph = Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream input(argv[3]);
    std::vector<Node> sources;
    Node value;
    while (input >> value) sources.push_back(value);
    std::sort(sources.begin(),sources.end());
    if (!input.eof() || sources.empty() || sources.back()>=graph.n
        || std::adjacent_find(sources.begin(),sources.end())!=sources.end())
        throw std::invalid_argument("invalid source pool");
    std::filesystem::create_directories(argv[6]);
    build_flows(graph,sources,argv[6],std::stoul(argv[4]),std::stoul(argv[5]));
}
