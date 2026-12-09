#pragma once

#include "rank.hpp"

namespace failure_reach {

// A descriptor combines a payload offset, first hop and interval count. The
// all-ones first-hop field is reserved for a target outside this row's horizon.
class VariableRecordRow {
    static constexpr unsigned field_bits=3;
    static constexpr uint64_t field_mask=(1u<<field_bits)-1;
    static constexpr unsigned offset_shift=2*field_bits;
    static_assert(max_hops<field_mask);

    std::vector<uint64_t> masks;
    std::vector<uint32_t> prefix;
    std::vector<uint64_t> headers;
    std::vector<Edge> edges;
    std::vector<uint8_t> last;
    Node nodes, source;
    Edge edge_count;
    int cap;

    uint64_t header(Node target) const {
        if (masks.empty()) return headers[target];
        const uint64_t bit=uint64_t(1)<<(target%64);
        const uint64_t mask=masks[target/64];
        if (!(mask&bit)) return field_mask;
        return headers[prefix[target/64]+__builtin_popcountll(mask&(bit-1))];
    }

public:
    explicit VariableRecordRow(const RankRow& original)
        :masks(original.masks),prefix(original.prefix),nodes(original.nodes),
         source(original.source),edge_count(original.edge_count),cap(original.cap) {
        const auto& records=original.packed.rows.empty() ? original.values : original.packed.rows;
        size_t intervals=0;
        for (const auto& record : records) intervals+=record.size;
        headers.reserve(records.size());
        edges.reserve(intervals);
        last.reserve(intervals);
        for (const auto& record : records) {
            if (record.first==unreachable) {
                headers.push_back(field_mask);
                continue;
            }
            // A row has at most one record per Node and at most max_hops
            // intervals per record, so its offset fits the remaining bits.
            const uint64_t offset=edges.size();
            headers.push_back((offset<<offset_shift)|(uint64_t(record.size)<<field_bits)|record.first);
            edges.insert(edges.end(),record.edges.begin(),record.edges.begin()+record.size);
            last.insert(last.end(),record.last.begin(),record.last.begin()+record.size);
        }
    }

    Milestones record(Node target) const {
        const auto value=header(target);
        const auto first=value&field_mask;
        Milestones result;
        if (first==field_mask) return result;
        result.first=first;
        result.size=(value>>field_bits)&field_mask;
        const size_t offset=value>>offset_shift;
        for (size_t i=0;i<result.size;++i) {
            result.edges[i]=edges[offset+i];
            result.last[i]=last[offset+i];
        }
        return result;
    }

    bool allows(const Query& q) const {
        if (q.s!=source || q.t>=nodes || q.failed>=edge_count || q.k<0 || q.k>cap)
            throw std::out_of_range("query outside variable-record row");
        const auto value=header(q.t);
        if ((value&field_mask)>unsigned(q.k)) return false;
        const size_t offset=value>>offset_shift;
        const size_t count=(value>>field_bits)&field_mask;
        for (size_t i=offset;i<offset+count;++i) {
            if (edges[i]==q.failed && last[i]>=q.k) return false;
        }
        return true;
    }

    size_t directory_bytes() const {
        return masks.capacity()*sizeof(uint64_t)+prefix.capacity()*sizeof(uint32_t);
    }
    size_t metadata_bytes() const { return headers.capacity()*sizeof(uint64_t); }
    size_t interval_bytes() const { return edges.capacity()*sizeof(Edge)+last.capacity(); }
};
}
