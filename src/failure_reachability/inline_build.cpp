#include "inline_records.hpp"
#include <filesystem>
#include <iostream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
using namespace failure_reach;
using CompactRow=InlineRecordRow<true,true>;
using Clock=std::chrono::steady_clock;

Milestones read(const RankRow& row,Node v) {
    const auto* value=row.lookup(v);
    return value ? *value : Milestones{};
}
Milestones read(const CompactRow& row,Node v) { return row.record(v); }

template<class Row>
void measure(const Graph& graph,const std::vector<Node>& sources,
             const std::string& method,int round,std::ostream& out) {
    std::vector<Row> rows;
    const auto start=Clock::now();
    rows.reserve(sources.size());
    {
        RankBuilder builder(graph);
        for (Node s:sources) {
            if constexpr (std::is_same_v<Row,RankRow>) rows.push_back(builder.build(s,max_hops));
            else if (method=="native") rows.push_back(builder.build<true,false,false,false,Row>(s,max_hops));
            else rows.emplace_back(builder.build(s,max_hops));
        }
    }
    const auto elapsed=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
    rusage peak{};
    getrusage(RUSAGE_SELF,&peak);
    size_t bytes=rows.capacity()*sizeof(Row)+sources.size()*sizeof(Node);
    for (const Row& row:rows) bytes+=row.bytes();
    uint64_t hash=14695981039346656037ULL;
    uint64_t slots=0,directory=0,intervals=0,singletons=0,long_records=0;
    auto add=[&](uint32_t word) {hash=(hash^word)*1099511628211ULL;};
    if (round==-1) for (size_t i=0;i<rows.size();++i) {
        add(sources[i]);
        size_t reachable=0;
        for (Node v=0;v<graph.n;++v) {
            auto entry=read(rows[i],v);
            if (entry.first==unreachable) continue;
            ++reachable;
            intervals+=entry.size;
            singletons+=entry.size==1;
            long_records+=entry.size>=2;
            add(v); add(entry.first); add(entry.size);
            for (int k=0;k<entry.size;++k) { add(entry.edges[k]); add(entry.last[k]); }
        }
        bool sparse=RankRow::sparse(graph.n,reachable);
        slots+=sparse?reachable:graph.n;
        if (sparse) directory+=((uint64_t(graph.n)+63)/64)*(sizeof(uint64_t)+sizeof(Node));
    }
    if (round==-1) {
        uint64_t expected=directory+(sizeof(Row)+sizeof(Node))*sources.size();
        if constexpr (std::is_same_v<Row,RankRow>) expected+=slots*sizeof(Milestones);
        else {
            auto tail_bytes=graph.side[1].neighbors.size()<=(uint64_t(1)<<29)?4u:5u;
            expected+=slots*sizeof(uint64_t)+(intervals-singletons)*tail_bytes;
        }
        if (bytes!=expected) throw std::runtime_error("space identity mismatch on this build");
    }
    out<<method<<'\t'<<round<<'\t'<<elapsed<<'\t'<<peak.ru_maxrss<<'\t'<<bytes;
    if (round==-1) out<<'\t'<<hash<<'\t'<<slots<<'\t'<<directory<<'\t'<<intervals
                     <<'\t'<<singletons<<'\t'<<long_records;
    else out<<"\t\t\t\t\t\t";
    out<<'\n';
}
}

int main(int argc,char** argv) {
    if (argc!=5) throw std::invalid_argument("inline_build N EDGES SOURCES OUTPUT");
    const auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream source_file(argv[3]);
    std::vector<Node> sources;
    for (Node s;source_file>>s;) sources.push_back(s);
    if (sources.empty() || std::filesystem::exists(argv[4])) throw std::runtime_error("sources or output");
    std::ofstream(argv[4])<<"method\tround\tbuild_ns\tpeak_kib\tindex_B\tdigest\tslots\tdirectory_B\tintervals\tsingletons\tlong_records\n";
    const std::array<std::string,3> names{"fixed","convert","native"};
    for (int round=-1;round<5;++round) for (int slot=0;slot<3;++slot) {
        const auto method=names[(slot+round+1)%3];
        pid_t pid=fork();
        if (pid<0) throw std::runtime_error("fork failed");
        if (pid==0) {
            std::ofstream out(argv[4],std::ios::app);
            if (method=="fixed") measure<RankRow>(graph,sources,method,round,out);
            else measure<CompactRow>(graph,sources,method,round,out);
            out.close();
            _exit(out?0:1);
        }
        int status=0;
        if (waitpid(pid,&status,0)!=pid || status) return 1;
    }
}
