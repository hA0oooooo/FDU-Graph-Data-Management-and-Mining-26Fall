#pragma once
#include "ulkr.hpp"
#define PACKED_LABELS_LIBRARY
#include "../cover/packed_labels.cpp"

namespace ulkr {
// Same hub order, distances, row encoding and append order as scalar alpha=1.
inline TwoHop packed_lower(const Graph& g,int threads) {
    std::array<Adj,2> lists;
    for(int d=0;d<2;++d) {
        lists[d].resize(g.n);
        const auto& a=g.side[d];
        for(Node v=0;v<g.n;++v)
            lists[d][v].assign(a.neighbors.begin()+a.offsets[v],a.neighbors.begin()+a.offsets[v+1]);
    }
    auto result=packed_index(lists[1],lists[0],"pll",threads);
    return TwoHop(std::move(result.out_labels),std::move(result.in_labels));
}
}
