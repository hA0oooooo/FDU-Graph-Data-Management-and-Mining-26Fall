#include "inline_records.hpp"
#include "variable_records.hpp"
#include <atomic>
#include <filesystem>
#include <iostream>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using Clock = std::chrono::steady_clock;
constexpr size_t visits=1'000'000;
int64_t ns(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

struct Stream {
    std::string name;
    std::vector<Query> requests;
    std::vector<bool> labels;
    size_t yes=0, zero=0, single=0, multi=0, scans=0, rejected=0, flips=0;
};

size_t slot(const std::vector<Node>& sources,Node s) {
    return std::lower_bound(sources.begin(),sources.end(),s)-sources.begin();
}

Stream load(const std::string& name,const char* path,const Graph& graph,
            const std::vector<Node>& sources,const std::vector<RankRow>& base) {
    Stream stream{};
    stream.name=name;
    std::ifstream f(path);
    std::string header;
    std::getline(f,header);
    if (header!="source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted")
        throw std::runtime_error("unexpected input schema");
    Query q;
    int original,after;
    const auto& out=graph.side[1];
    while (f>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>original>>after) {
        const size_t i=slot(sources,q.s);
        if (i==sources.size() || sources[i]!=q.s || q.u>=graph.n ||
            q.failed<out.offsets[q.u] || q.failed>=out.offsets[q.u+1] ||
            out.neighbors[q.failed]!=q.v)
            throw std::runtime_error("request outside frozen source or edge domain");
        const auto* m=base[i].lookup(q.t);
        bool label=after<=q.k;
        if ((bool(m && m->first<=q.k))!=(original<=q.k) || base[i].allows(q)!=label)
            throw std::runtime_error("rank and frozen oracle disagree");
        stream.requests.push_back(q);
        stream.labels.push_back(label);
        stream.yes+=label;
        stream.flips+=original<=q.k && !label;
        if (!m || m->first>q.k) { ++stream.rejected; continue; }
        if (!m->size) ++stream.zero;
        else if (m->size==1) ++stream.single;
        else ++stream.multi;
        for (unsigned j=0;j<m->size;++j) {
            ++stream.scans;
            if (m->edges[j]==q.failed && q.k<=m->last[j]) break;
        }
    }
    if (!f.eof() || stream.requests.empty()) throw std::runtime_error("incomplete workload");
    return stream;
}

template<class Row>
size_t dynamic_bytes(const Row& r) { return r.bytes(); }
size_t dynamic_bytes(const VariableRecordRow& r) {
    return r.directory_bytes()+r.metadata_bytes()+r.interval_bytes();
}

template<class Row>
size_t replay(const std::vector<Row>& rows,const std::vector<Node>& sources,const Stream& stream) {
    size_t yes=0;
    for (const auto& q:stream.requests) yes+=rows[slot(sources,q.s)].allows(q);
    std::atomic_signal_fence(std::memory_order_seq_cst);
    return yes;
}

constexpr const char* names[]={"fixed","legacy","split","inline","packed","inline-packed"};

template<class Row>
void measure(const std::vector<RankRow>& ranks,const std::vector<Node>& sources,
             const std::vector<Stream>& profiles,const Stream& warm,
             int method,int round,int batch,int64_t rank_ns) {
    std::vector<Row> converted;
    auto start=Clock::now();
    if constexpr(!std::is_same_v<Row,RankRow>) {
        converted.reserve(ranks.size());
        for (const auto& r:ranks) converted.emplace_back(r);
    }
    const auto conversion_ns=method==0 ? 0 : ns(start);
    const auto& rows=[&]() -> const std::vector<Row>& {
        if constexpr(std::is_same_v<Row,RankRow>) return ranks;
        else return converted;
    }();
    size_t bytes=rows.capacity()*sizeof(Row)+sources.capacity()*sizeof(Node);
    for (const auto& r:rows) bytes+=dynamic_bytes(r);

    for (size_t j=0;j<profiles.size();++j) {
        const auto& p=profiles[(j+round+batch)%profiles.size()];
        if (replay(rows,sources,warm)!=warm.yes) throw std::runtime_error("warm answers mismatch");
        start=Clock::now();
        auto first=replay(rows,sources,p);
        auto first_ns=ns(start);
        if (first!=p.yes) throw std::runtime_error("first pass answer mismatch");
        const size_t passes=(visits+p.requests.size()-1)/p.requests.size();
        // Warm each layout with identical work before the measured replay.
        size_t warm_sum=0;
        const size_t prepasses=(visits/4+p.requests.size()-1)/p.requests.size();
        for (size_t i=0;i<prepasses;++i) warm_sum+=replay(rows,sources,p);
        if (warm_sum!=prepasses*p.yes) throw std::runtime_error("prepass mismatch");
        start=Clock::now();
        size_t total=0;
        for (size_t i=0;i<passes;++i) total+=replay(rows,sources,p);
        auto elapsed=ns(start);
        if (total!=passes*p.yes) throw std::runtime_error("replay mismatch");
        // Check individual labels outside timed loops (checksum alone is insufficient).
        for (size_t i=0;i<p.requests.size();++i) {
            const Query& q=p.requests[i];
            if (rows[slot(sources,q.s)].allows(q)!=p.labels[i]) throw std::runtime_error("wrong exact answer");
        }
        std::cout<<batch<<'\t'<<round<<'\t'<<names[method]<<'\t'<<p.name<<'\t'
                 <<p.requests.size()<<'\t'<<p.yes<<'\t'<<p.flips<<'\t'<<p.rejected<<'\t'
                 <<p.zero<<'\t'<<p.single<<'\t'<<p.multi<<'\t'<<p.scans<<'\t'<<bytes<<'\t'
                 <<rank_ns<<'\t'<<conversion_ns<<'\t'<<first_ns<<'\t'<<passes<<'\t'<<elapsed<<'\n';
    }
    if constexpr (!std::is_same_v<Row,RankRow>) {
        if (round==0) {
            for (size_t i=0;i<rows.size();++i) for (Node v=0;v<ranks[i].nodes;++v) {
                auto m=rows[i].record(v);
                const auto* ref=ranks[i].lookup(v);
                if (bool(ref)!=(m.first!=unreachable) ||
                    (ref && (m.first!=ref->first || m.size!=ref->size ||
                             m.edges!=ref->edges || m.last!=ref->last)))
                    throw std::runtime_error("nonidentical certificate");
            }
        }
    }
}
}

int main(int argc,char** argv) {
    if (argc<8 || argc%2!=0) throw std::invalid_argument("N EDGES SOURCES BATCH WARM [PROFILE FILE]+");
    const auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::vector<Node> sources;
    std::ifstream f(argv[3]);
    for (Node s;f>>s;) sources.push_back(s);
    std::sort(sources.begin(),sources.end());
    if (sources.empty() || std::adjacent_find(sources.begin(),sources.end())!=sources.end())
        throw std::invalid_argument("invalid source cohort");
    const int batch=std::stoi(argv[4]);
    auto start=Clock::now();
    std::vector<RankRow> ranks;
    ranks.reserve(sources.size());
    {
        RankBuilder builder(graph);
        for (auto s:sources) ranks.push_back(builder.build(s,max_hops));
    }
    const auto rank_ns=ns(start);
    auto warm=load("warm",argv[5],graph,sources,ranks);
    std::vector<Stream> profiles;
    for (int i=6;i<argc;i+=2) profiles.push_back(load(argv[i],argv[i+1],graph,sources,ranks));
    std::cout<<"batch\tround\tlayout\tprofile\trequests\tyes\tflips\trejected\tempty\tsingleton\tmulti\t"
               "interval_scans\tindex_B\tbase_build_ns\tconvert_ns\tonepass_ns\tpasses\treplay_ns\n"<<std::flush;
    for (int round=0;round<5;++round) for (int j=0;j<6;++j) {
        const int method=(j+round+batch*3)%6;
        const pid_t pid=fork();
        if (pid<0) throw std::runtime_error("fork failed");
        if (pid==0) {
            auto run=[&]<class Row>(){measure<Row>(ranks,sources,profiles,warm,method,round,batch,rank_ns);};
            switch (method) {
                case 0: run.template operator()<RankRow>(); break;
                case 1: run.template operator()<VariableRecordRow>(); break;
                case 2: run.template operator()<InlineRecordRow<false,false>>(); break;
                case 3: run.template operator()<InlineRecordRow<true,false>>(); break;
                case 4: run.template operator()<InlineRecordRow<false,true>>(); break;
                case 5: run.template operator()<InlineRecordRow<true,true>>(); break;
            }
            std::cout.flush(); _exit(0);
        }
        int status;
        if (waitpid(pid,&status,0)!=pid || status) throw std::runtime_error("layout measurement incomplete");
    }
}
