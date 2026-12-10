#include "rank.hpp"
#include <fstream>
#include <iostream>
#include <map>
#include <random>

namespace {
using namespace failure_reach;

struct Request {
    Query q;
    bool frozen_yes;
};

bool held_out(const Query& q) {
    // Keep every request for a given source, target and threshold on the same side.
    uint64_t h=14695981039346656037ULL;
    for (uint32_t value: {q.s,q.t,uint32_t(q.k)})
        for (unsigned b=0;b<32;b+=8) h=(h^((value>>b)&255))*1099511628211ULL;
    return (h>>32)&1;
}

std::map<Node,RankRow> build(const Graph& graph,const std::vector<Node>& sources) {
    RankBuilder builder(graph);
    std::map<Node,RankRow> result;
    for (Node s:sources) result.emplace(s,builder.build(s,max_hops));
    return result;
}

Graph remove_arc(const Graph& old,Edge removed) {
    const auto& out=old.side[1];
    std::vector<std::pair<Node,Node>> arcs;
    arcs.reserve(out.neighbors.size()-1);
    for (Node u=0;u<old.n;++u)
        for (Edge id=out.offsets[u];id<out.offsets[u+1];++id)
            if (id!=removed) arcs.emplace_back(u,out.neighbors[id]);
    return Graph(old.n,arcs);
}

void check_diamond() {
    const Graph graph(4,{{0,1},{0,2},{1,3},{2,3}});
    const auto old=build(graph,{0});
    const Query e{0,3,2,0,1,0}, f{0,3,2,0,2,1};
    const Graph after=remove_arc(graph,f.failed);
    Search oracle(after);
    const auto refreshed=build(after,{0});
    if (!old.at(0).allows(e) || !old.at(0).allows(f) || oracle.run(e,true) || refreshed.at(0).allows(e))
        throw std::runtime_error("two surviving singleton paths need not share a witness");
}

void confirm(const Graph& old,const std::vector<Node>& sources,const std::vector<Request>& input,
             const std::map<Node,RankRow>& original,Edge removed,const char* selection,size_t training) {
    const auto snapshot=remove_arc(old,removed);
    const auto rebuilt=build(snapshot,sources);
    Search truth(snapshot);
    const auto& old_out=old.side[1];
    const Node failed_from=std::upper_bound(old_out.offsets.begin(),old_out.offsets.end(),removed)-old_out.offsets.begin()-1;
    uint64_t yes=0,no=0,stale_yes=0,stale_no=0,excluded=0;
    uint64_t extra_no=0,unresolved_yes=0,unresolved_no=0;
    for (const auto& row:input) {
        Query q=row.q;
        if (!held_out(q)) continue;
        if (q.failed==removed) { ++excluded; continue; }
        if (q.failed>removed) --q.failed;
        const auto& out=snapshot.side[1];
        if (q.failed<out.offsets[q.u] || q.failed>=out.offsets[q.u+1] || out.neighbors[q.failed]!=q.v)
            throw std::runtime_error("snapshot failure ID mismatch");
        bool actual=truth.run(q,true);
        if (rebuilt.at(q.s).allows(q)!=actual)
            throw std::runtime_error("updated index differs from exact search");
        Query permanent=row.q;
        permanent.failed=removed;
        permanent.u=failed_from;
        permanent.v=old_out.neighbors[removed];
        const bool survives_permanent=original.at(q.s).allows(permanent);
        if ((!row.frozen_yes || !survives_permanent) && actual)
            throw std::runtime_error("unsafe singleton negative certificate");
        if (row.frozen_yes) {
            if (!survives_permanent) ++extra_no;
            else if (actual) ++unresolved_yes;
            else ++unresolved_no;
        }
        row.frozen_yes ? ++yes : ++no;
        stale_yes+=row.frozen_yes && !actual;
        stale_no+=!row.frozen_yes && actual;
    }
    if (stale_no!=0) throw std::runtime_error("monotonicity failed");
    std::cout<<selection<<'\t'<<removed<<'\t'<<failed_from<<'\t'<<old_out.neighbors[removed]<<'\t'
             <<training<<'\t'<<yes+no<<'\t'<<excluded<<'\t'<<yes<<'\t'<<no<<'\t'<<stale_yes<<'\t'<<stale_no
             <<'\t'<<extra_no<<'\t'<<unresolved_yes+unresolved_no<<'\t'<<unresolved_yes<<'\t'<<unresolved_no<<'\n';
}
}

int main(int argc,char** argv) {
    if (argc!=5) throw std::invalid_argument("lifecycle_drift N EDGES SOURCES REQUESTS");
    check_diamond();
    auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream src(argv[3]),requests(argv[4]);
    std::vector<Node> sources;
    for (Node v;src>>v;) sources.push_back(v);
    const auto original=build(graph,sources);
    Search truth(graph);
    const auto& out=graph.side[1];
    std::string header;
    std::getline(requests,header);
    std::vector<Request> input;
    std::map<Edge,size_t> training_flips;
    size_t training=0;
    int d,after;
    Query q;
    while (requests>>q.s>>q.t>>q.k>>q.failed>>q.u>>q.v>>d>>after) {
        if (q.failed<out.offsets[q.u] || q.failed>=out.offsets[q.u+1] || out.neighbors[q.failed]!=q.v)
            throw std::runtime_error("original failure ID mismatch");
        const bool yes=after<=q.k;
        if (original.at(q.s).allows(q)!=yes || truth.run(q,true)!=yes)
            throw std::runtime_error("frozen demand mismatch");
        if (!held_out(q)) {
            ++training;
            if (d<=q.k && !yes) ++training_flips[q.failed];
        }
        input.push_back({q,yes});
    }
    if (!requests.eof() || training_flips.empty() || training==input.size())
        throw std::runtime_error("empty train or test support");
    const auto most=std::max_element(training_flips.begin(),training_flips.end(),
                                    [](auto a,auto b){return a.second<b.second;});
    std::mt19937_64 engine(218411);
    std::uniform_int_distribution<Edge> pick(0,out.neighbors.size()-1);
    std::cout<<"selection\tremoved_id\tfrom\tto\ttraining\theld_out\texcluded_same_edge\told_yes\told_no\t"
                "stale_yes\tstale_no\textra_no\tunresolved\tunresolved_yes\tunresolved_no\n";
    confirm(graph,sources,input,original,pick(engine),"uniform",training);
    confirm(graph,sources,input,original,most->first,"training-max-flips",training);
}
