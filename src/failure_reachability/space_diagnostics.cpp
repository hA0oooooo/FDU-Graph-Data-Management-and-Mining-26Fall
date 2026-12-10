#include "rank.hpp"
#include "../baselines/failure/replacement.hpp"

#include <iostream>
#include <map>

using namespace failure_reach;

namespace {
struct Paths {
    size_t outside_h = 0, beyond_k = 0, empty = 0, scanned_true = 0, scanned_false = 0;
    size_t inspected_edges = 0;
};

void describe(const RankRow& row, std::ostream& out) {
    const bool sparse = row.packed.rows.empty();
    const auto& records = sparse ? row.values : row.packed.rows;
    size_t reached = 0, edges = 0;
    for (const auto& record : records) {
        reached += record.first != unreachable;
        edges += record.size;
    }

    constexpr size_t entry_bytes = sizeof(Edge) + sizeof(uint8_t);
    const size_t directory = row.masks.size()*sizeof(uint64_t) + row.prefix.size()*sizeof(uint32_t);
    const size_t metadata = records.size() * (sizeof(Milestones) - max_hops*entry_bytes);
    const size_t used = edges*entry_bytes;
    const size_t unused = (max_hops*records.size()-edges)*entry_bytes;
    const size_t spare = (row.masks.capacity()-row.masks.size())*sizeof(uint64_t) +
                         (row.prefix.capacity()-row.prefix.size())*sizeof(uint32_t) +
                         (records.capacity()-records.size())*sizeof(Milestones);
    if (directory+metadata+used+unused+spare != row.bytes())
        throw std::runtime_error("fixed-row byte accounting mismatch");
    const size_t overhead = sizeof(RankRow) + sizeof(Node);  // row object and one source ID
    // The bounded replacement implementations store one direct target rank for every
    // node and one replacement record per reached target. Group sums are checked
    // against each measured native index before the estimates are published.
    const size_t replacement_directory = size_t(row.nodes)*sizeof(Node);
    const size_t replacement_records = reached*sizeof(fault_baseline::ReplacementRow);
    const size_t replacement_object = sizeof(fault_baseline::ReplacementTable)+sizeof(Node);
    out << row.source << '\t' << (sparse ? "rank" : "dense") << '\t' << row.nodes << '\t'
        << reached << '\t' << records.size() << '\t' << edges << '\t' << directory << '\t'
        << metadata << '\t' << used << '\t' << unused << '\t' << spare << '\t' << overhead
        << '\t' << (row.bytes()+overhead) << '\t' << replacement_directory << '\t'
        << replacement_records << '\t' << replacement_object << '\n';
}

void audit_stream(const Graph& graph, const std::map<Node,RankRow>& rows,
                  const std::string& profile, const std::string& input, std::ostream& out) {
    std::map<Node,Paths> paths;
    for (auto& entry : rows) paths.emplace(entry.first,Paths{});
    std::ifstream file(input);
    std::string header;
    if (!std::getline(file,header) || header != "source\ttarget\tk\tfailed\tfrom\tto\toriginal\tdeleted")
        throw std::runtime_error("unexpected workload header");
    Query q;
    int original, deleted;
    while (file >> q.s >> q.t >> q.k >> q.failed >> q.u >> q.v >> original >> deleted) {
        const auto& outgoing = graph.side[1];
        if (q.u >= graph.n || q.failed < outgoing.offsets[q.u] ||
            q.failed >= outgoing.offsets[q.u+1] || outgoing.neighbors[q.failed] != q.v)
            throw std::runtime_error("invalid failed edge");
        const auto& row = rows.at(q.s);
        const bool answer = row.allows(q);
        const auto* record = row.lookup(q.t);
        if (((record && record->first <= q.k) != (original <= q.k)) || answer != (deleted <= q.k))
            throw std::runtime_error("diagnostic disagrees with frozen deletion oracle");
        auto& counts = paths.at(q.s);
        if (!record) ++counts.outside_h;
        else if (record->first > q.k) ++counts.beyond_k;
        else if (record->size == 0) ++counts.empty;
        else {
            if (answer) ++counts.scanned_true;
            else ++counts.scanned_false;
            for (int i=0; i<record->size; ++i) {
                ++counts.inspected_edges;
                if (record->edges[i] == q.failed && q.k <= record->last[i]) break;
            }
        }
    }
    if (!file.eof()) throw std::runtime_error("invalid workload row");
    for (const auto& [s,c] : paths)
        out << profile << '\t' << s << '\t' << c.outside_h << '\t' << c.beyond_k << '\t'
            << c.empty << '\t' << c.scanned_true << '\t' << c.scanned_false << '\t'
            << c.inspected_edges << '\n';
}
}

int main(int argc,char** argv) {
    if (argc < 8 || argc%2 != 0)
        throw std::invalid_argument("space_diagnostics N EDGES SOURCES ROWS PATHS PROFILE INPUT [...]");
    auto graph = Graph::load(std::stoul(argv[1]),argv[2]);
    std::ifstream source_file(argv[3]);
    std::ofstream by_source(argv[4]), by_path(argv[5]);
    if (!source_file || !by_source || !by_path) throw std::runtime_error("cannot open files");
    by_source << "source\tlayout\tnodes\treached\trecord_slots\tintervals\tdirectory_B\tmetadata_padding_B"
                 "\teffective_interval_B\tunused_interval_slot_B\tspare_capacity_B\tobject_and_source_B\tindex_B"
                 "\treplacement_directory_B\treplacement_record_B\treplacement_object_and_source_B\n";
    by_path << "profile\tsource\toutside_h\tbeyond_k\tempty_certificate\tnonempty_true"
               "\tnonempty_flip\tintervals_examined\n";
    RankBuilder builder(graph);
    std::map<Node,RankRow> rows;
    for (Node source; source_file >> source;) {
        auto [it,inserted] = rows.emplace(source,builder.build(source,max_hops));
        if (!inserted) throw std::runtime_error("duplicate source");
        describe(it->second,by_source);
    }
    if (!source_file.eof() || rows.empty()) throw std::runtime_error("invalid source list");
    for (int i=6; i<argc; i+=2) audit_stream(graph,rows,argv[i],argv[i+1],by_path);
}
