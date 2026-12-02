// Unit-edge-weight specialization of WKRI, Algorithms 1, 3--5 (arXiv v2).
#define main label_program_main
#include "../cover/labels.cpp"
#undef main

int main(int argc, char** argv) {
    if (argc != 5) throw std::invalid_argument("lwkri|gwkri N edges benchmark.tsv");
    const std::string method = argv[1];
    if (method != "lwkri" && method != "gwkri") throw std::invalid_argument(method);
    Adj out(std::stoi(argv[2])), in(out.size());
    std::ifstream edges(argv[3]), requests(argv[4]);
    int s, t, k, d;
    while (edges >> s >> t) {
        out.at(s).push_back(t);
        in.at(t).push_back(s);
    }
    std::string header;
    std::getline(requests, header);
    std::vector<Query> queries;
    while (requests >> s >> t >> k >> d) queries.push_back({s,t,k});
    if (!edges.eof() || !requests.eof() || header != "s\tt\tk\td" || queries.empty())
        throw std::runtime_error("invalid graph or query file");

    const auto started = Clock::now();
    Index index(out, in, "vcrea", 1, false); // Greedy maximum residual degree cover.
    std::sort(index.order.begin(), index.order.end(), [&](int a, int b) {
        auto da = out[a].size() + in[a].size(), db = out[b].size() + in[b].size();
        return da != db ? da > db : a < b;
    });
    const bool global = method == "gwkri";
    if (global) {
        std::fill(index.out_receiver.begin(), index.out_receiver.end(), true);
        std::fill(index.in_receiver.begin(), index.in_receiver.end(), true);
    }
    index.extend(method, 0);
    const double build_s = std::chrono::duration<double>(Clock::now() - started).count();
    uint64_t ready = khop_bench::rss_kib();
    auto timing = khop_bench::measure(queries.size(), [&](size_t i) {
        const auto& q = queries[i];
        return index.query(q.s, q.t, q.k);
    });
    rusage usage{};
    getrusage(RUSAGE_SELF,&usage);
    std::string answers;
    for (auto yes : timing.answers) answers.push_back('0' + yes);
    std::cout.precision(12);
    std::cout << "{\"build_s\":" << build_s << ",\"index_bytes\":" << index.allocated_bytes()
              << ",\"ready_kib\":" << ready << ",\"peak_kib\":" << usage.ru_maxrss
              << ",\"batch_ns\":" << timing.median_ns << ",\"first_batch_ns\":" << timing.first_ns
              << ",\"repeats\":" << timing.repeats << ",\"hubs\":" << index.order.size()
              << ",\"entries\":" << index.entries << ",\"answers\":\"" << answers << "\"}\n";
}
