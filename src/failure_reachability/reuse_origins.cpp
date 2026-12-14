// Trace the producer of each currently valid bound. Instrumentation is never timed.
#include "demand.hpp"
#include <iostream>
#include <map>
#include <set>
#include <tuple>

using namespace failure_reach;
using Requests = std::vector<Query>;
using Id = uint32_t;
using Triple = std::tuple<Node, Edge, Node>;
using Fault = std::pair<Node, Edge>;
enum Stream { RAW, QUAD, TRIPLE, MULTI_TARGET, MULTI_K, FIRST_FAULT, FIRST_EDGE, N_STREAMS };
constexpr const char* names[] = {"original", "unique-quad", "unique-triple", "multi-target",
                               "multi-k", "one-per-source-edge", "one-per-edge"};
using Selection = std::array<std::vector<Id>, N_STREAMS>;

// Selection uses only the public request keys. Keep original input order in every arm.
Selection select(const Requests& input) {
    std::map<Triple, std::set<int>> budgets;
    std::map<Fault, size_t> targets;
    std::map<Fault, Node> varied;
    std::set<Edge> edges;
    Selection keep;
    for (Id id=0; id<input.size(); ++id) {
        const Query& q = input[id];
        Fault key{q.s, q.failed};
        auto& ks = budgets[{q.s, q.failed, q.t}];
        keep[RAW].push_back(id);
        if (!ks.insert(q.k).second) continue;
        keep[QUAD].push_back(id);
        if (ks.size() != 1) continue;
        keep[TRIPLE].push_back(id);
        if (++targets[key] == 1) keep[FIRST_FAULT].push_back(id);
        if (edges.insert(q.failed).second) keep[FIRST_EDGE].push_back(id);
    }
    for (Id id : keep[TRIPLE]) {
        auto& q = input[id];
        Fault key{q.s, q.failed};
        if (targets.at(key) > 1) keep[MULTI_TARGET].push_back(id);
        if (budgets.at({q.s, q.failed, q.t}).size() > 1) varied.try_emplace(key, q.t);
    }
    for (Id id : keep[QUAD]) {
        auto& q = input[id];
        auto found = varied.find({q.s, q.failed});
        if (found != varied.end() && found->second == q.t) keep[MULTI_K].push_back(id);
    }
    return keep;
}

struct Witness {
    Id writer, reader;
    Node state;
    int bound, budget;
};
struct Summary {
    Count roots=0, yes=0, expanded=0, scans=0, hits=0, shared=0, reused_requests=0;
    Count origins[4][2][2]{}; // producer category, negative/positive, root/recursive
    std::array<std::vector<Witness>, 2> examples;
};
struct Bound {
    int value;
    Id writer=UINT32_MAX;
};
struct Slot {
    Edge edge=UINT32_MAX;
    Node state=0;
    Bound low{-1}, high{max_hops+1};
};

class Trace {
    const FirstArrival& first;
    const khop::Adjacency& in;
    const Requests& input;
    std::vector<Slot> slots;
    unsigned mask; // 1: retain negatives, 2: retain positives between requests
    Summary& stats;
    bool reused=false;

    Slot& get(Edge edge, Node v, Id id) {
        auto& x = slots[(uint64_t(edge)*2654435761u+v)%slots.size()];
        if (x.edge!=edge || x.state!=v) x={edge,v};
        if (!(mask&1) && x.low.writer!=id) x.low={-1};
        if (!(mask&2) && x.high.writer!=id) x.high={max_hops+1};
        return x;
    }

    bool solve(Id id, Node v, int k) {
        const auto& q = input[id];
        int a = first.decide(v, q.failed, k);
        if (a >= 0) return a;
        bool recursive = k < q.k;
        stats.roots += !recursive;
        const auto& x = get(q.failed, v, id);
        if (k <= x.low.value || k >= x.high.value) {
            bool positive = k >= x.high.value;
            const auto& b = positive ? x.high : x.low;
            const auto& prev = input.at(b.writer);
            int cat = b.writer==id ? 0 : prev.t!=q.t ? 3 : prev.k!=q.k ? 2 : 1;
            ++stats.origins[cat][positive][recursive];
            ++stats.hits;
            stats.shared += v != q.t;
            if (cat == 3) {
                reused = true;
                auto& examples = stats.examples[positive];
                if (examples.empty() || examples.front().reader>id)
                    examples = {{b.writer,id,v,b.value,k}};
            }
            return positive;
        }
        ++stats.expanded;
        bool yes=false, skip=v==q.v;
        for (Edge j=in.offsets[v]; j<in.offsets[v+1]; ++j) {
            ++stats.scans;
            Node u=in.neighbors[j];
            if (skip && u==q.u) {skip=false; continue;}
            if (solve(id, u, k-1)) {yes=true; break;}
        }
        // A recursive collision can evict the slot. Reacquire it and retain the
        // original writer if this proof does not strengthen the live bound.
        auto& saved = get(q.failed, v, id);
        if (yes && k<saved.high.value) saved.high={k,id};
        if (!yes && k>saved.low.value) saved.low={k,id};
        if (saved.low.value >= saved.high.value) throw std::runtime_error("contradictory bounds");
        return yes;
    }
public:
    Trace(const FirstArrival& dag, const Graph& g, const Requests& flow, unsigned policy, Summary& out)
        :first(dag), in(g.side[0]), input(flow), slots(4096), mask(policy), stats(out) {}
    bool allows(Id id) {
        reused = false;
        bool yes = solve(id, input[id].t, input[id].k);
        stats.reused_requests += reused;
        stats.yes += yes;
        return yes;
    }
};

void replay(const Graph& graph, const char* file, int stream) {
    std::ifstream f(file);
    std::string header;
    std::getline(f, header);
    Requests input;
    std::vector<uint8_t> truth;
    Query q;
    int d, r;
    while (f >> q.s >> q.t >> q.k >> q.failed >> q.u >> q.v >> d >> r) {
        input.push_back(q);
        truth.push_back(r <= q.k);
    }
    if (!f.eof() || input.empty()) throw std::runtime_error("invalid frozen input");
    auto selected = select(input);
    std::map<Node, Selection> per_source;
    for (int j=0; j<N_STREAMS; ++j)
        for (Id i : selected[j]) per_source[input[i].s][j].push_back(i);
    Summary stats[N_STREAMS][4]{};
    DemandStats ref[N_STREAMS]{};
    // Cache keys include the source. Interleaving distinct sources cannot
    // affect the trace; retaining one source at a time bounds memory.
    for (const auto& [s, group] : per_source) {
        FirstArrival first(graph,s,max_hops);
        for (int j=0; j<N_STREAMS; ++j) {
            if (group[j].empty()) continue;
            for (unsigned p=0; p<4; ++p) {
                Trace trace(first,graph,input,p,stats[j][p]);
                for (Id i : group[j])
                    if (trace.allows(i)!=truth[i]) throw std::runtime_error("trace answer mismatch");
            }
            Demand original(graph,s,max_hops,4096,true);
            for (Id i : group[j])
                if (original.allows(input[i],&ref[j])!=truth[i]) throw std::runtime_error("Demand mismatch");
        }
    }
    for (int j=0; j<N_STREAMS; ++j) {
        auto& z = stats[j][3];
        const auto& a = ref[j];
        if (z.hits!=a.hits || z.scans!=a.scans || z.roots!=a.roots ||
            z.expanded!=a.expanded || z.shared!=a.shared) throw std::runtime_error("trace differs from Demand");
        std::set<Fault> keys;
        for (Id i : selected[j]) keys.insert({input[i].s, input[i].failed});
        std::cout << "T\t" << stream << '\t' << names[j] << '\t' << selected[j].size() << '\t' << keys.size()
                  << '\t' << z.roots << '\t' << z.yes << '\t' << z.reused_requests;
        for (const auto& m : stats[j]) {
            if (m.roots!=z.roots || m.yes!=z.yes) throw std::runtime_error("inconsistent admission");
            std::cout << '\t' << m.scans;
        }
        for (const auto& cat : z.origins) for (const auto& sign : cat)
            for (Count count : sign) std::cout << '\t' << count;
        std::cout << '\n';
        for (int sign=0; sign<2; ++sign) for (const auto& w : z.examples[sign]) {
            auto& prev = input[w.writer];
            auto& next = input[w.reader];
            std::cout << "E\t" << stream << '\t' << names[j] << '\t' << sign << '\t' << prev.s << '\t'
                      << prev.failed << '\t' << w.state << '\t' << w.writer+1 << '\t' << prev.t << '\t'
                      << prev.k << '\t' << w.bound << '\t' << w.reader+1 << '\t' << next.t << '\t'
                      << next.k << '\t' << w.budget << '\n';
        }
    }
}

int main(int argc, char** argv) {
    auto graph = Graph::load(std::stoul(argv[1]),argv[2]);
    for (int i=3; i<argc; ++i) replay(graph,argv[i],i-3);
}
