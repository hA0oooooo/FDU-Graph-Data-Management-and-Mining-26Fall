#include "ulkr.hpp"
#include "../../radius/query_io.hpp"
#include "../../benchmark_metrics.hpp"
#include <iostream>
#include <iomanip>
#include <sys/resource.h>

int main(int argc,char** argv) {
    if(argc!=4) throw std::invalid_argument("ulkr nodes edges frozen-query-tsv");
    auto g=khop::Graph::load(std::stoul(argv[1]),argv[2]);
    auto qs=khop::load_queries(argv[3],g.n,-1);
    using Clock=std::chrono::steady_clock;
    double anchor_us=0;
    {
        khop::Search search(g);
        auto anchor=khop_bench::measure(qs.size(),[&](size_t i){return search.run(qs[i]).yes;});
        for(size_t i=0;i<qs.size();++i) khop::check(qs[i],{bool(anchor.answers[i]),'F',0});
        anchor_us=double(anchor.median_ns)/1000/qs.size();
    }
    auto start=Clock::now();
    ulkr::Solver solver(g,ulkr::degree_order(g));
    auto end=Clock::now();
    auto [up,ua]=solver.upper.bytes();
    auto [lo,la]=solver.lower.bytes();
    auto ready=khop_bench::rss_kib();
    auto timing=khop_bench::measure(qs.size(),[&](size_t i){return solver.query(qs[i]);});
    size_t errors=0;
    for(size_t i=0;i<qs.size();++i)
        errors+=(timing.answers[i]!=(qs[i].d>=0 && qs[i].d<=qs[i].k));
    rusage usage{}; getrusage(RUSAGE_SELF,&usage);
    std::cout<<std::setprecision(15)<<"{\"queries\":"<<qs.size()<<",\"checked\":"<<qs.size()
        <<",\"mismatches\":"<<errors<<",\"build_s\":"<<std::chrono::duration<double>(end-start).count()
        <<",\"index_bytes\":"<<up+lo<<",\"index_allocated_bytes\":"<<ua+la
        <<",\"upper_payload_bytes\":"<<up<<",\"lower_payload_bytes\":"<<lo
        <<",\"mean_us\":"<<double(timing.median_ns)/1000/qs.size()
        <<",\"first_batch_s\":"<<double(timing.first_ns)/1e9<<",\"query_repeats\":"<<timing.repeats
        <<",\"ready_rss_kib\":"<<ready<<",\"peak_rss_kib\":"<<usage.ru_maxrss
        <<",\"bibfs_mean_us\":"<<anchor_us<<",\"predictions\":\"";
    for(auto value:timing.answers) std::cout<<char('0'+value);
    std::cout<<"\"}\n";
    return errors?1:0;
}
