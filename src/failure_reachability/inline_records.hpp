#pragma once

#include "rank.hpp"

namespace failure_reach {

// Reached targets use three bits each for first hop and interval count.
// The upper 58 bits are either a tail offset or the sole (edge,last) pair.
template<bool InlineOne, bool Fuse>
class InlineRecordRow {
    static constexpr uint64_t mask=7;
    static_assert(max_hops<mask);
    std::vector<uint64_t> masks;
    std::vector<Node> prefix;
    std::vector<uint64_t> descriptors;
    std::vector<Edge> pool;
    std::vector<uint8_t> last;
    Node nodes, source;
    Edge edge_count;
    int cap;

    bool fused_tail() const {
        // In the wide domain the original 32-bit edge plus a byte is lossless.
        return Fuse && edge_count<=(uint64_t{1}<<29);
    }
    static uint64_t token(Edge e,unsigned end) { return (uint64_t(e)<<3)|end; }
    static size_t tail_length(unsigned count) { return InlineOne && count==1 ? 0 : count; }
    void reserve_tail(size_t n) {
        pool.reserve(n);
        if (!fused_tail()) last.reserve(n);
    }
    uint64_t append(const Milestones& entry) {
        if (entry.first==unreachable) return mask;
        const auto count=entry.size;
        const uint64_t tag=(uint64_t(count)<<3)|entry.first;
        if constexpr (InlineOne) {
            if (count==1) return (token(entry.edges[0],entry.last[0])<<6)|tag;
        }
        const uint64_t offset=pool.size();
        if (fused_tail()) {
            for (unsigned i=0;i<count;++i)
                pool.push_back(static_cast<Edge>(token(entry.edges[i],entry.last[i])));
        } else {
            pool.insert(pool.end(),entry.edges.begin(),entry.edges.begin()+count);
            last.insert(last.end(),entry.last.begin(),entry.last.begin()+count);
        }
        return (offset<<6)|tag;
    }
    uint64_t descriptor(Node v) const {
        if (masks.empty()) return descriptors[v];
        const uint64_t bit=uint64_t{1}<<(v%64);
        const uint64_t word=masks[v/64];
        if (!(word&bit)) return mask;
        return descriptors[prefix[v/64]+__builtin_popcountll(word&(bit-1))];
    }

public:
    explicit InlineRecordRow(const RankRow& original)
        :masks(original.masks),prefix(original.prefix),nodes(original.nodes),source(original.source),
         edge_count(original.edge_count),cap(original.cap) {
        const auto& records=original.packed.rows.empty() ? original.values : original.packed.rows;
        size_t tails=0;
        for (const auto& entry:records) tails+=tail_length(entry.size);
        reserve_tail(tails);
        descriptors.reserve(records.size());
        for (const auto& entry:records) descriptors.push_back(append(entry));
    }

    template<class Fetch>
    InlineRecordRow(const Graph& graph,Node root,int limit,const std::vector<Node>& reached,Fetch fetch)
        :nodes(graph.n),source(root),edge_count(graph.side[1].neighbors.size()),cap(limit) {
        size_t tails=0;
        for (Node v:reached) tails+=tail_length(fetch(v).size);
        reserve_tail(tails);
        if (RankRow::sparse(nodes,reached.size())) {
            masks.resize((size_t(nodes)+63)/64);
            prefix.resize(masks.size());
            descriptors.reserve(reached.size());
            // RankBuilder sorts reachable IDs before emitting a sparse row.
            for (Node v:reached) {
                masks[v/64] |= uint64_t{1}<<(v%64);
                descriptors.push_back(append(RankRow::canonical(fetch(v))));
            }
            Node offset=0;
            for (size_t i=0;i<masks.size();++i) {
                prefix[i]=offset;
                offset+=__builtin_popcountll(masks[i]);
            }
        } else {
            descriptors.assign(nodes,mask);
            for (Node v:reached) descriptors[v]=append(RankRow::canonical(fetch(v)));
        }
    }

    bool allows(const Query& q) const {
        if (q.s!=source || q.t>=nodes || q.failed>=edge_count || q.k<0 || q.k>cap)
            throw std::out_of_range("query outside inline-record row");
        const auto value=descriptor(q.t);
        if ((value&mask)>unsigned(q.k)) return false;
        const unsigned count=(value>>3)&mask;
        const uint64_t data=value>>6;
        if constexpr (InlineOne) {
            if (count==1) return (data>>3)!=q.failed || (data&mask)<unsigned(q.k);
        }
        if (fused_tail()) {
            const Edge low=static_cast<Edge>(token(q.failed,q.k));
            const Edge span=7-unsigned(q.k);
            for (size_t i=data;i<data+count;++i)
                if (pool[i]-low<=span) return false;
        } else {
            for (size_t i=data;i<data+count;++i)
                if (pool[i]==q.failed && last[i]>=q.k) return false;
        }
        return true;
    }

    Milestones record(Node v) const {
        const auto value=descriptor(v);
        Milestones entry;
        if ((value&mask)==mask) return entry;
        entry.first=value&mask;
        entry.size=(value>>3)&mask;
        const uint64_t data=value>>6;
        if constexpr (InlineOne) {
            if (entry.size==1) {
                entry.edges[0]=data>>3;
                entry.last[0]=data&mask;
                return entry;
            }
        }
        for (unsigned i=0;i<entry.size;++i) {
            auto item=pool[data+i];
            entry.edges[i]=fused_tail() ? item>>3 : item;
            entry.last[i]=fused_tail() ? item&mask : last[data+i];
        }
        return entry;
    }
    size_t directory_bytes() const { return masks.capacity()*sizeof(uint64_t)+prefix.capacity()*sizeof(Node); }
    size_t metadata_bytes() const { return descriptors.capacity()*sizeof(uint64_t); }
    size_t interval_bytes() const { return pool.capacity()*sizeof(Edge)+last.capacity(); }
    size_t bytes() const { return directory_bytes()+metadata_bytes()+interval_bytes(); }
};
}
