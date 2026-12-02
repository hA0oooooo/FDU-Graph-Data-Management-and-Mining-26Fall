#pragma once
#include "ulkr.hpp"
#include <fstream>
namespace ulkr {
inline void write_upper(std::ostream& f,const TwoHop& index) {
    uint64_t n=index.rows[0].size();
    f.write(reinterpret_cast<const char*>(&n),sizeof(n));
    for(const auto& side:index.rows) for(const auto& row:side) {
        uint64_t size=row.bytes.size(),capacity=row.bytes.capacity();
        f.write(reinterpret_cast<const char*>(&size),sizeof(size));
        f.write(reinterpret_cast<const char*>(&capacity),sizeof(capacity));
        f.write(reinterpret_cast<const char*>(row.bytes.data()),size);
    }
    if(!f) throw std::runtime_error("could not write upper index");
}
inline TwoHop read_upper(const char* path,Node expected) {
    std::ifstream f(path,std::ios::binary);
    uint64_t n;
    if(!f.read(reinterpret_cast<char*>(&n),sizeof(n)) || n!=expected)
        throw std::runtime_error("upper index graph size differs");
    std::array<std::vector<Label>,2> rows;
    for(auto& side:rows) {
        side.resize(n);
        for(auto& row:side) {
            uint64_t size=0,capacity=0;
            f.read(reinterpret_cast<char*>(&size),sizeof(size));
            f.read(reinterpret_cast<char*>(&capacity),sizeof(capacity));
            if(!f || size>capacity) throw std::runtime_error("invalid upper row");
            row.bytes.reserve(capacity); row.bytes.resize(size);
            f.read(reinterpret_cast<char*>(row.bytes.data()),size);
        }
    }
    if(!f || f.peek()!=EOF) throw std::runtime_error("invalid upper index end");
    return TwoHop(std::move(rows[0]),std::move(rows[1]));
}
}
