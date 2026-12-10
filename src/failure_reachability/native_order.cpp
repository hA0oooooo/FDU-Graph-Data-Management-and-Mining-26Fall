#include "inline_records.hpp"
#include <chrono>
#include <fstream>
#include <iostream>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using Clock=std::chrono::steady_clock;
struct Stream {
    std::vector<Query> q;
    std::vector<uint8_t> truth;
};

Stream load(const char* file) {
    std::ifstream in(file);
    std::string header;
    std::getline(in,header);
    if(header!="source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted")
        throw std::runtime_error("unexpected columns");
    Stream stream;
    int d,after;
    Query q;
    while(in>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>d>>after) {
        stream.q.push_back(q);
        stream.truth.push_back(after<=q.k);
    }
    if(!in.eof() || stream.q.empty()) throw std::runtime_error("invalid stream");
    return stream;
}

template<class Row>
void visit(const std::vector<Row>& index,const std::vector<Node>& roots,
           const std::vector<Query>& queries,uint8_t* output) {
    for(size_t i=0;i<queries.size();++i) {
        const auto& q=queries[i];
        auto pos=std::lower_bound(roots.begin(),roots.end(),q.s)-roots.begin();
        output[i]=index.at(pos).allows(q);
    }
}

template<class Row>
void measure(const Graph& graph,const std::vector<Node>& sources,const Stream& warm,
             const std::array<Stream,2>& tapes,int round,const char* method,const char* path) {
    std::vector<Row> index;
    index.reserve(sources.size());
    {
        RankBuilder builder(graph);
        for(Node s:sources) index.push_back(builder.build<true,false,false,false,Row>(s,max_hops));
    }
    const size_t length=tapes[0].q.size();
    const size_t warm_passes=(250000+length-1)/length;
    const size_t passes=(1000000+length-1)/length;
    std::vector<Query> tape(length);
    std::vector<uint8_t> output(passes*length);
    std::ofstream out(path,std::ios::app);
    for(int step=0;step<2;++step) {
        // Each method has both execution orders across rounds; use the same treatment order for both layouts.
        const int profile=(round+step)%2;
        const auto& expected=tapes[profile].truth;
        std::copy(tapes[profile].q.begin(),tapes[profile].q.end(),tape.begin());
        visit(index,sources,warm.q,output.data());
        if(!std::equal(warm.truth.begin(),warm.truth.end(),output.begin()))
            throw std::runtime_error("warm-up mismatch");
        for(size_t i=0;i<warm_passes;++i) visit(index,sources,tape,output.data()+i*length);
        for(size_t i=0;i<warm_passes;++i) {
            if(!std::equal(expected.begin(),expected.end(),output.begin()+i*length))
                throw std::runtime_error("profile warm-up mismatch");
        }
        auto start=Clock::now();
        for(size_t i=0;i<passes;++i) visit(index,sources,tape,output.data()+i*length);
        auto ns=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
        for(size_t i=0;i<passes;++i) {
            if(!std::equal(expected.begin(),expected.end(),output.begin()+i*length))
                throw std::runtime_error("measured answer mismatch");
        }
        out<<round<<'\t'<<method<<'\t'<<(profile?"shuffled-blocks":"repeated-block")<<'\t'
           <<step<<'\t'<<tape.size()<<'\t'<<tape.size()*sizeof(Query)<<'\t'<<warm_passes*length<<'\t'
           <<passes*length<<'\t'<<ns<<'\n';
    }
    out.close();
    if(!out) throw std::runtime_error("write failed");
}
}

int main(int argc,char** argv) {
    if(argc!=8) throw std::invalid_argument("native_order N EDGES SOURCES WARM REPEAT SHUFFLE RAW");
    auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream in(argv[3]);
    std::vector<Node> roots;
    for(Node r;in>>r;) roots.push_back(r);
    std::sort(roots.begin(),roots.end());
    Stream warm=load(argv[4]);
    std::array<Stream,2> tapes{load(argv[5]),load(argv[6])};
    if(tapes[0].q.size()!=tapes[1].q.size()) throw std::runtime_error("different tape size");
    std::ofstream(argv[7])<<"round\tmethod\torder\tposition\ttape_rows\ttape_bytes\twarm_visits\tmeasured_visits\telapsed_ns\n";
    for(int r=0;r<5;++r) for(int step=0;step<2;++step) {
        int m=(r+step)%2;
        const auto pid=fork();
        if(pid<0) throw std::runtime_error("fork failed");
        if(!pid) {
            if(m) measure<InlineRecordRow<true,true>>(graph,roots,warm,tapes,r,"native",argv[7]);
            else measure<RankRow>(graph,roots,warm,tapes,r,"fixed",argv[7]);
            _exit(0);
        }
        int status=0;
        if(waitpid(pid,&status,0)!=pid || status!=0) return 1;
    }
}
