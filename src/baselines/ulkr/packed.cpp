#include "packed_lower.hpp"
#include "upper_storage.hpp"
#include "../../radius/query_io.hpp"
#include <iomanip>
#include <sched.h>

int main(int argc,char** argv) {
    if(argc!=6 && argc!=7) throw std::invalid_argument("packed-ulkr nodes edges query threads first-cpu [upper-index]");
    const int threads=std::stoi(argv[4]),cpu=std::stoi(argv[5]);
    cpu_set_t initial,single;
    if(sched_getaffinity(0,sizeof(initial),&initial)) throw std::runtime_error("build affinity");
    CPU_ZERO(&single); CPU_SET(cpu,&single);
    auto pin=[&](const cpu_set_t& cpus) {
        if(sched_setaffinity(0,sizeof(cpus),&cpus)) throw std::runtime_error("set affinity");
    };
    pin(single);
    auto g=khop::Graph::load(std::stoul(argv[1]),argv[2]);
    auto qs=khop::load_queries(argv[3],g.n,-1);
    double anchor;
    {
        khop::Search search(g);
        auto a=khop_bench::measure(qs.size(),[&](size_t i){return search.run(qs[i]).yes;});
        for(size_t i=0;i<qs.size();++i) khop::check(qs[i],{bool(a.answers[i]),'F',0});
        anchor=double(a.median_ns)/1e3/qs.size();
    }
    auto start=Clock::now();
    auto upper=argc==7 ? ulkr::read_upper(argv[6],g.n) : ulkr::TwoHop(g,ulkr::degree_order(g),17,true);
    auto up_done=Clock::now();
    auto [up,ua]=upper.bytes();
    std::cerr<<"upper complete: "<<up<<" bytes\n";
    pin(initial);
    auto lower=ulkr::packed_lower(g,threads);
    pin(single);
    auto [lo,la]=lower.bytes();
    ulkr::Solver solver(g,std::move(upper),std::move(lower));
    auto built=Clock::now();
    uint64_t ready=khop_bench::rss_kib();
    auto timing=khop_bench::measure(qs.size(),[&](size_t i){return solver.query(qs[i]);});
    size_t errors=0;
    for(size_t i=0;i<qs.size();++i)
        errors+=(timing.answers[i]!=(qs[i].d>=0 && qs[i].d<=qs[i].k));
    rusage usage{}; getrusage(RUSAGE_SELF,&usage);
    std::cout<<std::setprecision(15)<<"{\"queries\":"<<qs.size()<<",\"checked\":"<<qs.size()
        <<",\"mismatches\":"<<errors<<",\"build_s\":"<<std::chrono::duration<double>(built-start).count()
        <<",\"upper_local_s\":"<<std::chrono::duration<double>(up_done-start).count()
        <<",\"index_bytes\":"<<up+lo<<",\"index_allocated_bytes\":"<<ua+la
        <<",\"upper_payload_bytes\":"<<up<<",\"lower_payload_bytes\":"<<lo
        <<",\"mean_us\":"<<double(timing.median_ns)/1000/qs.size()
        <<",\"first_batch_s\":"<<double(timing.first_ns)/1e9<<",\"query_repeats\":"<<timing.repeats
        <<",\"ready_rss_kib\":"<<ready<<",\"peak_rss_kib\":"<<usage.ru_maxrss
        <<",\"bibfs_mean_us\":"<<anchor<<",\"predictions\":\"";
    for(auto v:timing.answers) std::cout<<char('0'+v);
    std::cout<<"\"}\n"; return errors?1:0;
}
