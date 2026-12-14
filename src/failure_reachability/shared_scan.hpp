#pragma once

#include "construct_stats.hpp"
#include "rank.hpp"
#include <bit>
#include <memory>

namespace failure_reach {

class SharedBuilder {
    const Graph& graph;
    using Mask = uint8_t;
    struct Flags {
        Mask active[2]{};
        Mask reached = 0, empty = 0;
    };

    // Grow by pages to bound peak memory when several source balls are large.
    struct Source {
        static constexpr unsigned block = 512;
        std::vector<std::unique_ptr<Milestones[]>> pages;
        std::vector<Node> vertices;

        Milestones& at(Node i) { return pages[i/block][i%block]; }
        Milestones& add(Node v, Node& index) {
            index = vertices.size();
            if (index%block == 0) pages.push_back(std::make_unique<Milestones[]>(block));
            vertices.push_back(v);
            return at(index);
        }
    };

public:
    explicit SharedBuilder(const Graph& g):graph(g) {}

    std::vector<RankRow> build(const std::vector<Node>& sources, int h,
                               ConstructStats* p=nullptr, bool share=true) const {
        const unsigned width=sources.size();
        if (sources.size()>8 || h<0 || h>max_hops)
            throw std::out_of_range("invalid shared batch or depth");
        if (!width) return {};
        const auto& adj=graph.side[1];
        std::vector<Flags> flags(graph.n);
        std::vector<Source> states(width);
        // Only read a slot after setting the corresponding reached bit.
        auto index=std::make_unique_for_overwrite<Node[]>(size_t(graph.n)*width);
        auto slot=[&](Node v,unsigned i)->Node& { return index[size_t(v)*width+i]; };
        std::vector<Node> current,next;
        for (unsigned i=0;i<width;++i) {
            Node s=sources[i];
            if (s>=graph.n) throw std::out_of_range("invalid shared source");
            Mask bit=1u<<i;
            if (!flags[s].active[0]) current.push_back(s);
            flags[s].active[0]|=bit;
            flags[s].reached|=bit;
            flags[s].empty|=bit;
            states[i].add(s,slot(s,i)).first=0;
        }

        std::array<Certificate,8> pred;
        for (int k=1;k<=h && !current.empty();++k) {
            auto update=[&](Node v, Edge e, unsigned i) {
                const Mask bit=1u<<i;
                auto& f=flags[v];
                const auto& from=pred[i];
                auto& pos=slot(v,i);
                if (!(f.reached&bit)) {
                    f.reached|=bit;
                    auto& a=states[i].add(v,pos);
                    a.first=k;
                    a.size=from.size+1;
                    for (int j=0;j<from.size;++j) a.edges[j]=from.edges[j];
                    a.edges[from.size]=e; // v was unreachable at k-1
                    a.last.fill(h);
                } else {
                    auto& a=states[i].at(pos);
                    if (a.first==k) {
                        // Newly discovered: keep only edges shared by all first arrivals.
                        uint8_t kept=0;
                        for (int j=0;j<a.size;++j)
                            if (a.edges[j]==e || from.has(a.edges[j])) a.edges[kept++]=a.edges[j];
                        a.size=kept;
                        if (!kept) f.empty|=bit;
                        return; // already scheduled, even if its set became empty
                    }
                    // Old row: closing at k-1 preserves the snapshot read this layer.
                    bool changed=false,live=false;
                    for (int j=0;j<a.size;++j) if (a.last[j]==h) {
                        if (a.edges[j]==e || from.has(a.edges[j])) live=true;
                        else { a.last[j]=k-1; changed=true; }
                    }
                    if (!changed) return;
                    if (!live) f.empty|=bit;
                }
                if (k==h) return;
                auto& mask=f.active[k&1];
                if (!mask) next.push_back(v);
                mask|=bit;
            };
            for (Node u:current) {
                Mask active=flags[u].active[(k-1)&1];
                flags[u].active[(k-1)&1]=0;
                const Edge begin=adj.offsets[u],end=adj.offsets[u+1];
                const bool multiple=(active&(active-1))!=0;
                if (p) {
                    auto logical=uint64_t(end-begin)*std::popcount(active);
                    p->scans+=share ? end-begin : logical;
                    p->extra+=logical;
                    p->primary+=multiple;
                    ++p->secondary;
                }
                for (unsigned bits=active;bits;bits&=bits-1) {
                    const unsigned i=std::countr_zero(bits);
                    pred[i]=states[i].at(slot(u,i)).at(k-1);
                }
                if (share && multiple) {
                    for (Edge e=begin;e<end;++e) {
                        Node v=adj.neighbors[e];
                        for (unsigned bits=active&~flags[v].empty;bits;bits&=bits-1)
                            update(v,e,std::countr_zero(bits));
                    }
                } else {
                    for (unsigned bits=active;bits;bits&=bits-1) {
                        const unsigned i=std::countr_zero(bits);
                        for (Edge e=begin;e<end;++e) {
                            Node v=adj.neighbors[e];
                            if (!(flags[v].empty&(1u<<i))) update(v,e,i);
                        }
                    }
                }
            }
            current.swap(next);
            next.clear();
        }

        std::vector<RankRow> rows;
        rows.reserve(width);
        for (unsigned i=0;i<width;++i) {
            auto& s=states[i];
            auto& vs=s.vertices;
            if (RankRow::sparse(graph.n,vs.size())) {
                if (vs.size()<graph.n/32) std::sort(vs.begin(),vs.end());
                else {
                    vs.clear();
                    for (Node v=0;v<graph.n;++v) if (flags[v].reached&(1u<<i)) vs.push_back(v);
                }
            }
            rows.emplace_back(graph,sources[i],h,vs,[&](Node v) { return s.at(slot(v,i)); });
            s.pages.clear();
        }
        return rows;
    }
};
}
