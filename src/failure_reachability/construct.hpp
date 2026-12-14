#pragma once
#include "exit_events.hpp"
#include "shared_scan.hpp"
#include "local_mix.hpp"
#include "../baselines/failure/fused_repair.hpp"

namespace failure_reach {
inline const std::array<const char*,9> constructions{
    "direct","fused","events","inplace","mix","push","repair","shared","separate"
};

inline std::vector<RankRow> construct(const Graph& g,const std::vector<Node>& roots,
                                      int h,int method,ConstructStats* p=nullptr) {
    std::vector<RankRow> rows;
    rows.reserve(roots.size());
    if (method==0) {
        RankBuilder builder(g);
        for (Node s:roots) {
            if (!p) rows.push_back(builder.build(s,h));
            else {
                RankBuildStats a;
                rows.push_back(builder.build<true,false,false,true>(s,h,&a));
                p->scans+=a.scans;
                p->extra+=a.active;
                p->primary+=a.changed;
                p->secondary+=a.reached;
            }
        }
    } else if (method==1) {
        FusedRepair builder(g);
        for (Node s:roots) {
            fault_baseline::SupportRepairStats a{};
            rows.push_back(builder.build(s,h,3,p?&a:nullptr));
            if (p) {
                p->scans+=a.ball_edges+a.boundary_scans+a.repair_scans;
                p->extra+=a.support_scans;
                p->primary+=a.processed_faults;
                p->secondary+=a.affected_targets;
            }
        }
    } else if (method==2 || method==3) {
        ExitBuilder builder(g);
        for (Node s:roots) rows.push_back(builder.build(s,h,p,method==2));
    } else if (method>=4 && method<=6) {
        MixBuilder builder(g);
        for (Node s:roots) rows.push_back(builder.build(s,h,p,method-4));
    } else if (method==7 || method==8) {
        return SharedBuilder(g).build(roots,h,p,method==7);
    } else throw std::invalid_argument("unknown builder");
    return rows;
}
}
