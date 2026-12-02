// Compute the two cover WKRI variants in one global build, then project the local rows.
#define COVER_CAPACITY_LIBRARY
#include "../cover/capacity.cpp"
#include <iomanip>
#include <memory>
#include <sched.h>
#include <malloc.h>
#include "parallel_tail.hpp"

double seconds(Clock::time_point began) { return std::chrono::duration<double>(Clock::now()-began).count(); }

void degree_order(Index& index) {
    std::sort(index.order.begin(),index.order.end(),[&](int a,int b) {
        auto da=index.out[a].size()+index.in[a].size(), db=index.out[b].size()+index.in[b].size();
        return da!=db?da>db:a<b;
    });
}

void global_rows(Index& i) {
    std::fill(i.out_receiver.begin(),i.out_receiver.end(),true);
    std::fill(i.in_receiver.begin(),i.in_receiver.end(),true);
}

void project(Index& i) {
    std::fill(i.out_receiver.begin(),i.out_receiver.end(),false);
    for(int u:i.order)i.out_receiver[u]=true;
    i.in_receiver=i.out_receiver;
    for(size_t v=0;v<i.out.size();++v)if(!i.out_receiver[v]) {
        Label().bytes.swap(i.in_labels[v].bytes);
        Label().bytes.swap(i.out_labels[v].bytes);
        i.in_labels[v].last=i.out_labels[v].last=0;
    }
    malloc_trim(0);
}

// The bit for root r is clean at u iff no shortest r-u path contains an earlier hub.
// This is exactly the witness test in the scalar pruned-label construction.
void packed_prefix(Index& i, int threads,int end) {
    auto ranks=root_ranks(i.out.size(),i.order);
    std::vector<std::unique_ptr<BitScratch>> scratch(threads);
    omp_set_dynamic(0);
    omp_set_num_threads(threads);
    #pragma omp parallel
    scratch[omp_get_thread_num()]=std::make_unique<BitScratch>(i.out.size());
    const int wave=128*threads;
    for(int first=0;first<end;first+=wave) {
        int stop=std::min(first+wave,end),groups=(stop-first+127)/128;
        for(int back=0;back<2;++back) {
            const auto& adj=back?i.in:i.out;
            const auto& opposite=back?i.out:i.in;
            auto& to=back?i.out_labels:i.in_labels;
            using Records=std::vector<std::vector<std::pair<int,int>>>;
            std::vector<Records> staged(groups);
            #pragma omp parallel for schedule(static)
            for(int g=0;g<groups;++g) {
                int begin=first+128*g, count=std::min(128,stop-begin);
                staged[g].resize(count*threads);
                scratch[omp_get_thread_num()]->count(adj,opposite,ranks,i.order,begin,count,
                    i.out.size(),true,&staged[g],false,nullptr,nullptr,threads);
            }
            uint64_t added=0;
            #pragma omp parallel for schedule(static) reduction(+:added)
            for(int shard=0;shard<threads;++shard) {
                for(int g=0;g<groups;++g) {
                    int begin=first+128*g, count=std::min(128,stop-begin);
                    for(int r=0;r<count;++r)
                        for(auto [v,d]:staged[g][shard*count+r]) {
                            to[v].append(begin+r,d);
                            ++added;
                        }
                }
            }
            i.entries+=added;
        }
        if(first==0 || stop%16384==0 || stop==end)
            std::cerr<<"packed_roots="<<stop<<"/"<<i.order.size()<<" entries="<<i.entries<<"\n";
    }
}

#ifndef WKRI_PRESSURE_LIBRARY
void measure(const Index& i,const std::vector<Query>& qs,const char* name,double build_s,
             double projection_s,int64_t entries) {
    auto ready=khop_bench::rss_kib();
    auto tm=khop_bench::measure(qs.size(),[&](size_t j){const auto& q=qs[j];return i.query(q.s,q.t,q.k);});
    rusage usage{};
    getrusage(RUSAGE_SELF,&usage);
    std::string bits;
    for(auto a:tm.answers)bits.push_back('0'+a);
    std::cout<<std::setprecision(12)<<"{\"method\":\""<<name<<"\",\"build_s\":"<<build_s
         <<",\"projection_s\":"<<projection_s<<",\"hubs\":"<<i.order.size()
         <<",\"entries\":"<<entries<<",\"index_bytes\":"<<i.allocated_bytes()<<",\"ready_kib\":"<<ready
         <<",\"peak_kib\":"<<usage.ru_maxrss<<",\"batch_ns\":"<<tm.median_ns
         <<",\"first_batch_ns\":"<<tm.first_ns<<",\"repeats\":"<<tm.repeats
         <<",\"answers\":\""<<bits<<"\"}\n"<<std::flush;
}

int main(int argc,char** argv) {
    if(argc!=7 && argc!=8)throw std::invalid_argument("N edges benchmark.tsv threads packed-percent query-cpu [scalar|wave]");
    const std::string tail=argc==8?argv[7]:"scalar";
    if(tail!="scalar" && tail!="wave")throw std::invalid_argument("tail must be scalar or wave");
    Adj out(std::stoi(argv[1])),in(out.size());
    std::ifstream edges(argv[2]),requests(argv[3]);
    int u,v,k,d;
    while(edges>>u>>v){out.at(u).push_back(v);in.at(v).push_back(u);}
    std::vector<Query> qs;
    std::string hdr;std::getline(requests,hdr);
    while(requests>>u>>v>>k>>d)qs.push_back({u,v,k});
    if(!edges.eof() || !requests.eof() || qs.empty() || hdr!="s\tt\tk\td")throw std::runtime_error("graph or query input");
    const int threads=std::stoi(argv[4]),pct=std::stoi(argv[5]);
    auto start=Clock::now();
    Index i(out,in,"vcrea",1,false);
    degree_order(i);
    global_rows(i);
    int stop=i.order.size()*uint64_t(pct)/100;
    if(stop) packed_prefix(i,threads,stop);
    if(stop<int(i.order.size())) {
        if(tail=="wave")parallel_global_tail(i,stop,threads);
        else i.extend("gwkri",stop);
    }
    const double build=seconds(start);
    cpu_set_t cpus; CPU_ZERO(&cpus); CPU_SET(std::stoi(argv[6]),&cpus);
    if(sched_setaffinity(0,sizeof(cpus),&cpus))throw std::runtime_error("set query affinity");
    measure(i,qs,"gwkri",build,0,i.entries);
    auto project_start=Clock::now();
    project(i);
    const double projection=seconds(project_start);
    measure(i,qs,"lwkri",build+projection,projection,-1);
}
#endif
