// Serve an interleaved workload from three simultaneously resident fixed-k indexes.
#define main fixed_k_cli
#include "kreach.cpp"
#undef main
#include <array>

struct MixedQuery { int s, t, k; };

int main(int argc, char** argv) {
    if (argc != 4) throw std::invalid_argument("mixed-kreach N EDGES REQUESTS");
    const int n = std::stoi(argv[1]);
    Adj out(n), in(n);
    std::ifstream edges(argv[2]), requests(argv[3]);
    if (!edges || !requests) throw std::runtime_error("cannot open graph or requests");
    int s, t, k;
    while (edges >> s >> t) { out.at(s).push_back(t); in.at(t).push_back(s); }
    std::vector<MixedQuery> queries;
    while (requests >> s >> t >> k) {
        if (k != 2 && k != 4 && k != 6) throw std::invalid_argument("expected k in {2,4,6}");
        queries.push_back({s,t,k});
    }
    if (!edges.eof() || !requests.eof() || queries.empty()) throw std::runtime_error("invalid input");

    const auto start = Clock::now();
    const std::array<KReach,3> indexes{KReach(out,in,2), KReach(out,in,4), KReach(out,in,6)};
    const auto built = Clock::now();
    const auto ready = khop_bench::rss_kib();
    uint64_t allocated = 0;
    for (const auto& index : indexes) {
        allocated += index.index_bytes + index.rows.capacity()*sizeof(CoreRow)
                     + index.rank.capacity()*sizeof(int) + (index.covered.capacity()+7)/8;
    }
    const auto timing = khop_bench::measure(queries.size(), [&](size_t i) {
        const auto& q = queries[i];
        return indexes[q.k/2-1].query(q.s,q.t);
    });
    std::cout << "{\"build_ns\":" << std::chrono::duration_cast<Nanoseconds>(built-start).count()
              << ",\"median_query_ns\":" << timing.median_ns << ",\"query_ns\":" << timing.first_ns
              << ",\"query_repeats\":" << timing.repeats << ",\"ready_rss_kib\":" << ready
              << ",\"index_allocated_bytes\":" << allocated << ",\"predictions\":\"";
    for (auto answer : timing.answers) std::cout.put(char('0'+answer));
    std::cout << "\"}\n";
}
