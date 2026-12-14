#include "../src/failure_reachability/local_mix.hpp"
#include <cassert>

using namespace failure_reach;

int main() {
    // Fault (0,1). The detour 0->2->1 certifies every descendant in A.
    Graph chain(5,{{0,1},{0,2},{2,1},{1,3},{3,4}});
    MixBuilder builder(chain);
    ConstructStats mix,push,repair;
    auto row=builder.build(0,6,&mix);
    builder.build(0,6,&push,1);
    builder.build(0,6,&repair,2);
    assert(mix.primary==2 && mix.secondary==2);
    assert(push.primary==4 && repair.secondary==4);
    assert(mix.scans==push.scans && mix.scans<repair.scans);
    assert(!row.allows({0,4,3,0,1,0}) && row.allows({0,4,4,0,1,0}));

    // The tight successors with two supports stay outside A. Here I=3, T=4.
    Graph spill(7,{{0,1},{0,2},{2,1},{1,3},{1,4},{2,4},{1,5},{2,5},{1,6},{2,6}});
    ConstructStats local;
    auto fallback=MixBuilder(spill).build(0,6,&local);
    assert(local.primary==0 && local.secondary==3);
    assert(fallback.allows({0,3,3,0,1,0}) && fallback.allows({0,4,2,0,1,0}));

    // Fault (0,1) disconnects 1. The replacement path reaches 2 at 3 hops,
    // then crosses the non-tight edge (2,3), so 4 needs five hops.
    Graph cross(7,{{0,1},{0,5},{5,6},{6,2},{1,2},{1,3},{2,3},{3,4}});
    MixBuilder along(cross);
    for (int mode:{0,1,2}) for (int h:{6,4,5}) {
        auto exact=along.build(0,h,nullptr,mode);
        assert(!exact.allows({0,1,h,0,1,0}));
        assert(!exact.allows({0,3,3,0,1,0}));
        assert(exact.allows({0,3,4,0,1,0}));
        assert(exact.allows({0,4,h,0,1,0})==(h>=5));
    }
}
