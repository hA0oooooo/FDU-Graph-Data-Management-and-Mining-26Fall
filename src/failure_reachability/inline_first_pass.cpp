#include "inline_records.hpp"
#include <filesystem>
#include <iostream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using Clock=std::chrono::steady_clock;
struct Stream {
    std::vector<Query> queries;
    std::vector<uint8_t> answers;
};
Stream load(const std::string& file) {
    std::ifstream f(file);
    std::string head;
    std::getline(f,head);
    if (head!="source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted")
        throw std::runtime_error("unexpected stream header");
    Stream data;
    Query q;
    int before,after;
    while (f>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>before>>after) {
        data.queries.push_back(q);
        data.answers.push_back(after<=q.k);
    }
    if (!f.eof() || data.queries.empty()) throw std::runtime_error("invalid stream");
    return data;
}

template<class Row>
void pass(const std::vector<Row>& index,const std::vector<Node>& roots,const Stream& stream,
          std::vector<uint8_t>& answers) {
    for (size_t j=0;j<stream.queries.size();++j) {
        const auto& q=stream.queries[j];
        size_t slot=std::lower_bound(roots.begin(),roots.end(),q.s)-roots.begin();
        answers[j]=index.at(slot).allows(q);
    }
}

template<class Row>
void experiment(const Graph& graph,const std::vector<Node>& roots,const Stream& warm,
                const Stream& measured,int round,const std::string& profile,
                const std::string& method,const char* path) {
    std::vector<Row> index;
    auto before=Clock::now();
    {
        index.reserve(roots.size());
        RankBuilder builder(graph);
        for (Node s:roots) index.push_back(builder.build<true,false,false,false,Row>(s,max_hops));
    }
    auto after=Clock::now();
    const auto build=std::chrono::duration_cast<std::chrono::nanoseconds>(after-before).count();
    std::vector<uint8_t> pre(warm.queries.size()), answers(measured.queries.size());
    pass(index,roots,warm,pre);
    if (pre!=warm.answers) throw std::runtime_error("incorrect warm-up");
    before=Clock::now();
    pass(index,roots,measured,answers);
    const auto cost=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-before).count();
    if (answers!=measured.answers) throw std::runtime_error("incorrect response");
    size_t bytes=roots.size()*sizeof(Node)+index.capacity()*sizeof(Row);
    for (const auto& row:index) bytes+=row.bytes();
    std::ofstream out(path,std::ios::app);
    out<<profile<<'\t'<<round<<'\t'<<method<<'\t'<<answers.size()<<'\t'<<build<<'\t'<<cost<<'\t'<<bytes<<'\n';
    out.close();
    if(!out) throw std::runtime_error("cannot save measured responses");
}
}

int main(int argc,char** argv) {
    if(argc!=8) throw std::invalid_argument("inline_first_pass N EDGES SOURCES WARM NATURAL PRESSURE RESULT");
    auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream f(argv[3]);
    std::vector<Node> roots;
    for(Node s;f>>s;) roots.push_back(s);
    std::sort(roots.begin(),roots.end());
    if(roots.empty() || std::filesystem::exists(argv[7])) throw std::runtime_error("empty sources or result exists");
    auto warm=load(argv[4]);
    std::array<Stream,2> streams{load(argv[5]),load(argv[6])};
    std::ofstream(argv[7])<<"profile\tround\tmethod\tqueries\tbuild_ns\tquery_ns\tindex_B\n";
    for(int round=0;round<5;++round) for(int order=0;order<2;++order) for(int j=0;j<2;++j) {
        auto p=(order+round)%2;
        auto method=(round+j+order)%2;
        auto pid=fork();
        if(pid<0) throw std::runtime_error("fork failed");
        if(!pid) {
            auto name=p?"pressure":"natural";
            if(method) experiment<InlineRecordRow<true,true>>(graph,roots,warm,streams[p],round,name,"native",argv[7]);
            else experiment<RankRow>(graph,roots,warm,streams[p],round,name,"fixed",argv[7]);
            _exit(0);
        }
        int status=0;
        if(waitpid(pid,&status,0)!=pid || status) return 1;
    }
}
