#pragma once

#include "rank.hpp"

#include <bit>

namespace failure_reach {

// An experimental target directory over an unmodified canonical RankRow.
template<unsigned Width>
class BlockDirectory {
    static_assert(Width >= 64 && Width%64 == 0 && Width <= std::numeric_limits<uint16_t>::max());
    static constexpr unsigned words = Width/64;

    struct Block {
        uint32_t first_record, local_begin;
        uint16_t count;
    };

    Node nodes, source;
    Edge edge_count;
    int cap;
    std::vector<uint64_t> occupied;
    std::vector<uint32_t> block_prefix;
    std::vector<Block> blocks;
    std::vector<uint16_t> local_ids;
    std::vector<uint64_t> local_masks;
    std::vector<uint16_t> local_prefix;
    std::vector<Milestones> records;

    static bool uses_mask(size_t count) {
        return count*sizeof(uint16_t) >= words*(sizeof(uint64_t)+sizeof(uint16_t));
    }

    void append(Node block_id, const uint16_t* values, uint16_t count) {
        occupied[block_id/64] |= uint64_t(1)<<(block_id%64);
        const auto first_record=uint32_t(records.size()-count);
        if (!uses_mask(count)) {
            blocks.push_back({first_record,uint32_t(local_ids.size()),count});
            local_ids.insert(local_ids.end(),values,values+count);
            return;
        }

        blocks.push_back({first_record,uint32_t(local_masks.size()),count});
        const size_t first_mask=local_masks.size();
        local_masks.resize(first_mask+words);
        for (unsigned i=0; i<count; ++i) {
            unsigned local=values[i];
            local_masks[first_mask+local/64] |= uint64_t(1)<<(local%64);
        }
        uint16_t next=0;
        for (unsigned word=0; word<words; ++word) {
            local_prefix.push_back(next);
            next+=std::popcount(local_masks[first_mask+word]);
        }
    }

public:
    explicit BlockDirectory(const RankRow& row)
        : nodes(row.nodes), source(row.source), edge_count(row.edge_count), cap(row.cap) {
        occupied.resize((size_t(nodes)+size_t(Width)*64-1)/(size_t(Width)*64));
        block_prefix.resize(occupied.size());

        std::array<uint16_t,Width> in_block;
        Node current=0;
        uint16_t count=0;
        auto visit=[&](Node v, const Milestones& record) {
            const Node block_id=v/Width;
            if (block_id!=current && count) {
                append(current,in_block.data(),count);
                count=0;
            }
            current=block_id;
            in_block[count++]=v%Width;
            records.push_back(record);
        };
        if (!row.packed.rows.empty()) {
            records.reserve(std::count_if(row.packed.rows.begin(),row.packed.rows.end(),
                                          [](const Milestones& item) { return item.first!=unreachable; }));
            for (Node i=0; i<nodes; ++i) {
                const auto& item=row.packed.rows[i];
                if (item.first!=unreachable) visit(i,item);
            }
        } else {
            records.reserve(row.values.size());
            size_t record=0;
            for (size_t group=0; group<row.masks.size(); ++group) {
                uint64_t mask=row.masks[group];
                while (mask) {
                    visit(Node(group*64+std::countr_zero(mask)),row.values[record++]);
                    mask&=mask-1;
                }
            }
        }
        if (count) append(current,in_block.data(),count);

        uint32_t pos=0;
        for (size_t group=0; group<occupied.size(); ++group) {
            block_prefix[group]=pos;
            pos+=std::popcount(occupied[group]);
        }
    }

    bool empty_block(Node target) const {
        const Node block=target/Width;
        return !(occupied[block/64] & (uint64_t(1)<<(block%64)));
    }

    const Milestones* lookup(Node target) const {
        const Node block=target/Width;
        const uint64_t bit=uint64_t(1)<<(block%64);
        const auto mask=occupied[block/64];
        if (!(mask&bit)) return nullptr;
        const auto& entry=blocks[block_prefix[block/64]+std::popcount(mask&(bit-1))];
        const unsigned local=target%Width;
        if (!uses_mask(entry.count)) {
            const auto first=local_ids.begin()+entry.local_begin;
            const auto last=first+entry.count;
            const auto found=std::lower_bound(first,last,local);
            if (found==last || *found!=local) return nullptr;
            return &records[entry.first_record+(found-first)];
        }
        const size_t word=entry.local_begin+local/64;
        const uint64_t local_bit=uint64_t(1)<<(local%64);
        const auto local_mask=local_masks[word];
        if (!(local_mask&local_bit)) return nullptr;
        return &records[entry.first_record+local_prefix[word]+std::popcount(local_mask&(local_bit-1))];
    }

    bool allows(const Query& q) const {
        if (q.s!=source || q.t>=nodes || q.failed>=edge_count || q.k<0 || q.k>cap)
            throw std::out_of_range("query outside Direct-Rank row");
        const auto* item=lookup(q.t);
        return item && item->allows(q.failed,q.k);
    }

    size_t record_count() const { return records.size(); }

    size_t directory_bytes() const {
        return occupied.capacity()*sizeof(uint64_t)+block_prefix.capacity()*sizeof(uint32_t)
             +blocks.capacity()*sizeof(Block)+local_ids.capacity()*sizeof(uint16_t)
             +local_masks.capacity()*sizeof(uint64_t)+local_prefix.capacity()*sizeof(uint16_t);
    }

    size_t bytes() const { return directory_bytes()+records.capacity()*sizeof(Milestones); }
};

}
