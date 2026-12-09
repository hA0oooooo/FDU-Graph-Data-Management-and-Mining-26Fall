#include "rank.hpp"
#include <chrono>
#include <iostream>

namespace {
using namespace failure_reach;
using Clock = std::chrono::steady_clock;
constexpr uint32_t format=0x44524b31;

int64_t elapsed(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

template<class T>
void write(std::ostream& out,const T& item) {
    out.write(reinterpret_cast<const char*>(&item),sizeof(item));
}

template<class T>
T read(std::istream& in) {
    T item{};
    if (!in.read(reinterpret_cast<char*>(&item),sizeof(item)))
        throw std::runtime_error("truncated index header");
    return item;
}

template<class T>
void write_vector(std::ostream& out,const std::vector<T>& values) {
    static_assert(std::is_trivially_copyable_v<T>);
    write(out,uint32_t(values.size()));
    if (!values.empty())
        out.write(reinterpret_cast<const char*>(values.data()),values.size()*sizeof(T));
}

template<class T>
std::vector<T> read_vector(std::istream& in,size_t limit) {
    static_assert(std::is_trivially_copyable_v<T>);
    const auto count=read<uint32_t>(in);
    if (count>limit) throw std::runtime_error("index vector outside graph");
    std::vector<T> values(count);
    if (count && !in.read(reinterpret_cast<char*>(values.data()),count*sizeof(T)))
        throw std::runtime_error("truncated index vector");
    return values;
}

std::vector<Node> sources_from(const char* path) {
    std::ifstream file(path);
    std::vector<Node> sources;
    for (Node s;file>>s;) sources.push_back(s);
    if (!file.eof() || sources.empty()) throw std::runtime_error("invalid sources");
    std::sort(sources.begin(),sources.end());
    return sources;
}

void save(const std::vector<RankRow>& rows,const char* file) {
    std::ofstream out(file,std::ios::binary);
    write(out,format);
    write(out,rows.front().nodes);
    write(out,rows.front().edge_count);
    write(out,uint32_t(rows.size()));
    for (const auto& row : rows) {
        write(out,row.source);
        write(out,row.cap);
        write_vector(out,row.masks);
        write_vector(out,row.prefix);
        write_vector(out,row.values);
        write_vector(out,row.packed.rows);
    }
    out.flush();
    if (!out) throw std::runtime_error("could not save index");
}

std::vector<RankRow> load(const char* file,Node nodes,const std::vector<Node>& roots) {
    const Graph empty(0,{});
    std::ifstream in(file,std::ios::binary);
    if (read<uint32_t>(in)!=format || read<Node>(in)!=nodes)
        throw std::runtime_error("index header and graph differ");
    const Edge edges=read<Edge>(in);
    if (read<uint32_t>(in)!=roots.size())
        throw std::runtime_error("source count differs");
    std::vector<RankRow> rows;
    rows.reserve(roots.size());
    for (Node expected : roots) {
        const Node s=read<Node>(in);
        const int cap=read<int>(in);
        if (s!=expected || s>=nodes || cap<0 || cap>max_hops)
            throw std::runtime_error("index source or horizon differs");
        rows.emplace_back(empty,s,cap,std::vector<Node>{},[](Node) { return Milestones{}; });
        auto& row=rows.back();
        row.nodes=nodes;
        row.edge_count=edges;
        row.masks=read_vector<uint64_t>(in,(size_t(nodes)+63)/64);
        row.prefix=read_vector<uint32_t>(in,(size_t(nodes)+63)/64);
        row.values=read_vector<Milestones>(in,nodes);
        row.packed.rows=read_vector<Milestones>(in,nodes);
        if (row.masks.empty()) {
            if (!row.prefix.empty() || !row.values.empty() || row.packed.rows.size()!=nodes)
                throw std::runtime_error("invalid dense row");
        } else {
            if (row.prefix.size()!=row.masks.size() || !row.packed.rows.empty()
                || row.masks.size()!=(size_t(nodes)+63)/64)
                throw std::runtime_error("invalid rank row dimensions");
            uint32_t offset=0;
            for (size_t j=0;j<row.masks.size();++j) {
                if (row.prefix[j]!=offset) throw std::runtime_error("invalid rank prefix");
                offset+=__builtin_popcountll(row.masks[j]);
            }
            if (offset!=row.values.size()) throw std::runtime_error("invalid rank entries");
        }
    }
    if (in.peek()!=EOF) throw std::runtime_error("unexpected bytes after index");
    return rows;
}

struct Request { Query q; bool yes; };

std::vector<Request> queries(const char* path) {
    std::ifstream in(path);
    std::string header;
    std::getline(in,header);
    Query q;
    int before,after;
    std::vector<Request> requests;
    while (in>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>before>>after)
        requests.push_back({q,after<=q.k});
    if (!in.eof() || requests.empty()) throw std::runtime_error("invalid requests");
    return requests;
}

std::vector<RankRow> build(const Graph& graph,const std::vector<Node>& roots) {
    RankBuilder builder(graph);
    std::vector<RankRow> rows;
    rows.reserve(roots.size());
    for (Node s : roots) rows.push_back(builder.build(s,max_hops));
    return rows;
}
}

int main(int argc,char** argv) {
    if (argc!=7) throw std::invalid_argument("showcase_reload N EDGES SOURCES QUERIES SNAPSHOT save|build|load");
    const Node n=std::stoul(argv[1]);
    const auto roots=sources_from(argv[3]);
    const std::string_view method=argv[6];
    if (method!="save" && method!="build" && method!="load")
        throw std::invalid_argument("unknown reload method");
    const auto request=queries(argv[4]);
    std::vector<RankRow> indexes;
    int64_t init=0;
    if (method=="load") {
        auto start=Clock::now();
        indexes=load(argv[5],n,roots);
        init=elapsed(start);
    } else {
        auto graph=Graph::load(n,argv[2]);
        auto start=Clock::now();
        indexes=build(graph,roots);
        init=elapsed(start);
        if (method=="save") save(indexes,argv[5]);
    }
    std::vector<uint8_t> answers(request.size());
    auto start=Clock::now();
    for (size_t i=0;i<request.size();++i) {
        const auto& q=request[i].q;
        const auto it=std::lower_bound(roots.begin(),roots.end(),q.s);
        if (it==roots.end() || *it!=q.s) throw std::logic_error("request source not indexed");
        answers[i]=indexes[it-roots.begin()].allows(q);
    }
    const auto query=elapsed(start);
    for (size_t i=0;i<request.size();++i)
        if (bool(answers[i])!=request[i].yes)
            throw std::runtime_error("reloaded index answer differs");
    size_t bytes=indexes.capacity()*sizeof(RankRow);
    for (const auto& row : indexes) bytes+=row.bytes();
    std::cout<<method<<'\t'<<request.size()<<'\t'<<init<<'\t'<<query<<'\t'<<bytes<<'\n';
}
