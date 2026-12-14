#include "exit_events.hpp"
#include "local_mix.hpp"
#include "radius.hpp"
#include <iostream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

using namespace failure_reach;
using Clock = std::chrono::steady_clock;

struct Stream {
    std::vector<Query> queries;
    std::vector<uint8_t> answers;
    Stream(const Graph& g, Node s, const std::string& path) {
        std::ifstream in(path);
        std::string header;
        std::getline(in, header);
        const auto& out = g.side[1];
        Query q;
        int d, r;
        while (in >> q.s >> q.t >> q.k >> q.failed >> q.u >> q.v >> d >> r) {
            if (s != q.s || q.t >= g.n || q.u >= g.n || q.k < 0 || q.k > 6 ||
                q.failed < out.offsets[q.u] || q.failed >= out.offsets[q.u+1] ||
                out.neighbors[q.failed] != q.v || d < 0 || r < d || r > 7)
                throw std::runtime_error("invalid frozen query");
            queries.push_back(q);
            answers.push_back(r <= q.k);
        }
        if (!in.eof() || queries.empty()) throw std::runtime_error("missing stream");
    }
};

// A source is fixed for the lifetime of this cache. Compare every field after
// hashing: nearby thresholds can give opposite answers to the same failure.
struct CachedPrefix {
    struct Slot { Node t; Edge e; int8_t k = -1; bool yes; };
    Radius base;
    std::array<Slot, 2048> slots{};
    size_t misses = 0;
    CachedPrefix(const Graph& g, Node s): base(g, s, 6, 1024, -2, true, 4) {}
    bool allows(const Query& q) {
        size_t i = (uint64_t(q.t)*2654435761u ^ uint64_t(q.failed)*2246822519u ^ q.k) % slots.size();
        for (size_t j = 0; j < slots.size(); ++j, i = (i+1) % slots.size()) {
            auto& a = slots[i];
            if (a.k == -1) {
                ++misses;
                a = {q.t, q.failed, int8_t(q.k), base.allows(q)};
                return a.yes;
            }
            if (a.t == q.t && a.e == q.failed && a.k == q.k) return a.yes;
        }
        ++misses;
        return base.allows(q);
    }
    size_t bytes() const { return sizeof(*this) - sizeof(base) + base.bytes(); }
};

constexpr std::array names{"direct", "inplace", "push", "fix4-1", "cached"};
void measure(const Graph& g, Node s, const Stream& flow,
             const std::string& profile, int method, int round, int pos) {
    auto ns = [](auto start) {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
    };
    std::vector<uint8_t> answers(flow.queries.size());
    auto start = Clock::now();
    auto run = [&](auto index) {
        const auto build = ns(start);
        long long total = 0;
        for (int pass = 1; pass <= 128; ++pass) {
            auto begin = Clock::now();
            for (size_t i = 0; i < answers.size(); ++i)
                answers[i] = index.allows(flow.queries[i]);
            total += ns(begin);
            if (answers != flow.answers) throw std::logic_error("wrong answer during replay");
            if ((pass & (pass-1)) != 0) continue;
            rusage usage{};
            getrusage(RUSAGE_SELF, &usage);
            size_t bytes = index.bytes(), misses = 0;
            if constexpr (std::is_same_v<decltype(index), RankRow>) bytes += sizeof(index);
            if constexpr (std::is_same_v<decltype(index), CachedPrefix>) misses = index.misses;
            std::cout << s << '\t' << profile << '\t' << answers.size() << '\t' << round << '\t'
                      << pos << '\t' << names[method] << '\t' << pass << '\t' << build << '\t'
                      << total << '\t' << bytes << '\t' << usage.ru_maxrss << '\t' << misses << '\n';
        }
    };
    // Destruct temporary construction workspaces before stopping the build clock.
    if (method <= 2) {
        auto build = [&]() {
            if (method == 0) return RankBuilder(g).build(s, 6);
            if (method == 1) return ExitBuilder(g).build(s, 6, nullptr, false);
            return MixBuilder(g).build(s, 6, nullptr, 1);
        };
        run(build());
    } else if (method == 3) run(Radius(g, s, 6, 1024, -2, true, 4));
    else run(CachedPrefix(g, s));
}

int main(int argc, char** argv) {
    if (argc != 3) return 1;
    auto g = Graph::load(std::stoul(argv[1]), argv[2]);
    Node s;
    int offset;
    std::string profile, path;
    while (std::cin >> s >> profile >> path >> offset) {
        Stream flow(g, s, path);
        for (int r = 0; r < 5; ++r) for (int j = 0; j < 5; ++j) {
            auto pid = fork();
            if (!pid) {
                measure(g, s, flow, profile, (offset+r+j)%5, r, j);
                std::cout.flush();
                _exit(0);
            }
            int status;
            if (pid < 0 || waitpid(pid, &status, 0) != pid || status != 0) return 2;
        }
    }
}
