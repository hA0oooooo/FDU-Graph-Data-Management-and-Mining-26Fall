#include "demand.hpp"
#include "rank.hpp"
#include <iostream>
#include <sys/wait.h>
#include <unistd.h>

using namespace failure_reach;
using Clock = std::chrono::steady_clock;

struct Truth { int before, after; };
struct Flow {
    std::vector<Query> queries;
    std::vector<Truth> truth;
    Flow(const Graph& g, const std::vector<Node>& sources, const char* path) {
        std::ifstream input(path);
        std::string header;
        std::getline(input, header);
        Query q;
        Truth t;
        const auto& out = g.side[1];
        while (input >> q.s >> q.t >> q.k >> q.failed >> q.u >> q.v >> t.before >> t.after) {
            if (!std::binary_search(sources.begin(), sources.end(), q.s) || q.t >= g.n ||
                q.k < 0 || q.k > max_hops || q.u >= g.n || q.v >= g.n ||
                q.failed < out.offsets[q.u] || q.failed >= out.offsets[q.u+1] ||
                out.neighbors[q.failed] != q.v || t.before > t.after)
                throw std::runtime_error("invalid request");
            queries.push_back(q);
            truth.push_back(t);
        }
        if (!input.eof() || queries.empty()) throw std::runtime_error("invalid stream");
    }
};

auto elapsed(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

enum Method { DIRECT, DAG, REVERSE, ENDPOINT, ADAPTIVE };
constexpr const char* names[] = {"direct-rank", "dag-bi", "reverse", "endpoint", "adaptive"};

template<bool Diagnostic>
void measure(const Graph& g, const std::vector<Node>& sources, const Flow& flow, int method, int round) {
    const size_t n = flow.queries.size();
    std::vector<uint8_t> result(n), unresolved(Diagnostic ? n : 0);
    DemandStats stats;
    auto start = Clock::now();
    std::vector<Node> mapping = sources;
    auto evaluate = [&](auto answer, auto bytes) {
        auto build = elapsed(start);
        for (int pass=0; pass<2; ++pass) {
            stats = {};
            auto begin = Clock::now();
            for (size_t i=0; i<n; ++i) {
                const auto& q = flow.queries[i];
                size_t j = std::lower_bound(mapping.begin(), mapping.end(), q.s) - mapping.begin();
                auto roots = stats.roots;
                result[i] = answer(j, q);
                if constexpr (Diagnostic) unresolved[i] = stats.roots - roots;
            }
            auto query = elapsed(begin);
            size_t yes = 0, fallback_yes = 0;
            for (size_t i=0; i<n; ++i) {
                const auto& [d, r] = flow.truth[i];
                int k = flow.queries[i].k;
                if (result[i] != (r <= k)) throw std::runtime_error("answer mismatch");
                yes += result[i];
                if constexpr (Diagnostic) {
                    if (unresolved[i] != (method != DIRECT && d < k && r > d))
                        throw std::runtime_error("wrong first-arrival branch");
                    fallback_yes += unresolved[i] && result[i];
                }
            }
            std::cout << names[method] << '\t' << round << '\t' << pass << '\t' << n << '\t' << yes
                      << '\t' << bytes() + mapping.capacity()*sizeof(Node);
            if constexpr (Diagnostic)
                std::cout << '\t' << stats.roots << '\t' << fallback_yes << '\t' << stats.expanded
                          << '\t' << stats.scans << '\t' << stats.hits << '\t' << stats.shared;
            else std::cout << '\t' << build << '\t' << query;
            std::cout << '\n';
        }
    };
    if (method == DIRECT) {
        std::vector<RankRow> rows;
        rows.reserve(mapping.size());
        {
            RankBuilder builder(g);
            for (Node s : mapping) rows.push_back(builder.build(s, max_hops));
        }
        evaluate([&](size_t i, const Query& q){ return rows[i].allows(q); }, [&]{
            size_t b = rows.capacity()*sizeof(RankRow);
            for (const auto& row : rows) b += row.bytes();
            return b;
        });
    } else if (method == DAG) {
        std::vector<FirstArrival> rows;
        rows.reserve(mapping.size());
        for (Node s : mapping) rows.emplace_back(g, s, max_hops);
        Search search(g);
        evaluate([&](size_t i, const Query& q) {
            int a = rows[i].decide(q.t, q.failed, q.k);
            if (a >= 0) return bool(a);
            if constexpr (Diagnostic) ++stats.roots;
            return search.run(q, true);
        }, [&]{
            size_t b = search.bytes();
            for (const auto& row : rows) b += row.bytes();
            return b;
        });
    } else {
        std::vector<Demand> rows;
        rows.reserve(mapping.size());
        for (Node s : mapping) rows.emplace_back(g, s, max_hops, method == REVERSE ? 0 : 4096, method == ADAPTIVE);
        evaluate([&](size_t i, const Query& q){ return rows[i].allows(q, Diagnostic ? &stats : nullptr); }, [&]{
            size_t b = 0;
            for (const auto& row : rows) b += row.bytes();
            return b;
        });
    }
}

int main(int argc, char** argv) {
    if (argc != 5) return 1;
    Graph graph = Graph::load(std::stoul(argv[1]), argv[2]);
    std::ifstream source_file(argv[3]);
    std::vector<Node> sources;
    for (Node s; source_file >> s;) sources.push_back(s);
    std::sort(sources.begin(), sources.end());
    if (sources.empty() || sources.back() >= graph.n ||
        std::adjacent_find(sources.begin(), sources.end()) != sources.end())
        throw std::runtime_error("invalid source cohort");
    Flow flow(graph, sources, argv[4]);
    for (int round=-1; round<5; ++round) {
        for (int i=0; i<5; ++i) {
            int method = (i + round + 5) % 5;
            auto pid = fork();
            if (!pid) {
                if (round < 0) measure<true>(graph, sources, flow, method, round);
                else measure<false>(graph, sources, flow, method, round);
                std::cout.flush();
                _exit(0);
            }
            int status;
            if (pid < 0 || waitpid(pid, &status, 0) != pid || status)
                throw std::runtime_error("arrival replay failed");
        }
    }
}
