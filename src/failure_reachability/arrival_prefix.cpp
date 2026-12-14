#include "demand.hpp"
#include "rank.hpp"
#include <iostream>
#include <sys/wait.h>
#include <unistd.h>

using namespace failure_reach;
using Clock = std::chrono::steady_clock;
constexpr const char* names[] = {"direct-rank", "dag-bi", "reverse", "endpoint", "adaptive"};

struct Stream {
    std::vector<Query> input;
    std::vector<uint8_t> answers;
    std::vector<size_t> limits;
    explicit Stream(const char* path) {
        std::ifstream file(path);
        std::string header;
        std::getline(file, header);
        Query q;
        int d, r;
        while (file >> q.s >> q.t >> q.k >> q.failed >> q.u >> q.v >> d >> r) {
            input.push_back(q);
            answers.push_back(r <= q.k);
        }
        if (!file.eof() || input.empty()) throw std::runtime_error("invalid stream");
        for (size_t n : {100, 500, 1000, 2000, 5000, 10000, 20000, 50000})
            if (n < input.size()) limits.push_back(n);
        limits.push_back(input.size());
    }
};

int64_t elapsed(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

// No prefix is replayed. Only the final answer check reads the truth vector.
void measure(const Graph& g, const std::vector<Node>& sources, const Stream& flow, int method, int round) {
    std::vector<uint8_t> answers(flow.input.size());
    std::vector<int64_t> times(flow.limits.size());
    auto start = Clock::now();
    auto ids = sources;
    auto evaluate = [&](auto answer) {
        auto build = elapsed(start);
        size_t i = 0;
        auto begin = Clock::now();
        for (size_t p=0; p<flow.limits.size(); ++p) {
            for (; i<flow.limits[p]; ++i) {
                const auto& q = flow.input[i];
                size_t j = std::lower_bound(ids.begin(), ids.end(), q.s) - ids.begin();
                answers[i] = answer(j, q);
            }
            times[p] = elapsed(begin);
        }
        if (answers != flow.answers) throw std::runtime_error("prefix answer mismatch");
        for (size_t p=0; p<times.size(); ++p)
            std::cout << round << '\t' << names[method] << '\t' << flow.limits[p]
                      << '\t' << build << '\t' << times[p] << '\n';
    };
    if (method == 0) {
        std::vector<RankRow> rows;
        rows.reserve(ids.size());
        {
            RankBuilder builder(g);
            for (Node s : ids) rows.push_back(builder.build(s, max_hops));
        }
        evaluate([&](size_t j, const Query& q){return rows[j].allows(q);});
    } else if (method == 1) {
        std::vector<FirstArrival> rows;
        rows.reserve(ids.size());
        for (Node s : ids) rows.emplace_back(g, s, max_hops);
        Search search(g);
        evaluate([&](size_t j, const Query& q){
            int a = rows[j].decide(q.t, q.failed, q.k);
            return a < 0 ? search.run(q, true) : bool(a);
        });
    } else {
        std::vector<Demand> rows;
        rows.reserve(ids.size());
        for (Node s : ids) rows.emplace_back(g, s, max_hops, method == 2 ? 0 : 4096, method == 4);
        evaluate([&](size_t j, const Query& q){return rows[j].allows(q);});
    }
}

int main(int argc, char** argv) {
    if (argc != 5) return 1;
    Graph graph = Graph::load(std::stoul(argv[1]), argv[2]);
    std::ifstream file(argv[3]);
    std::vector<Node> sources;
    for (Node s; file >> s;) sources.push_back(s);
    std::sort(sources.begin(), sources.end());
    Stream stream(argv[4]);
    for (const auto& q : stream.input)
        if (!std::binary_search(sources.begin(), sources.end(), q.s))
            throw std::runtime_error("missing source");
    for (int r=0; r<5; ++r) for (int i=0; i<5; ++i) {
        auto pid = fork();
        if (!pid) {
            measure(graph, sources, stream, (i+r)%5, r);
            std::cout.flush();
            _exit(0);
        }
        int status;
        if (pid < 0 || waitpid(pid, &status, 0) != pid || status)
            throw std::runtime_error("prefix measurement failed");
    }
}
