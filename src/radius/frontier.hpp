#pragma once
#include "hotspot.hpp"

namespace khop {
struct FrontierStats {
    Count jumps=0, probes=0, enqueued=0, fallbacks=0;
};

class FrontierSearch {
    struct Layer {
        Node root;
        int radius;
        std::vector<Node> nodes;
    };
    struct Visit { uint32_t epoch=0; int depth=0; };
    const Graph& graph;
    const HotIndex& index;
    Search& fallback;
    const Count work_limit;
    std::vector<Layer> layers;
    std::vector<Visit> visited;
    std::vector<uint32_t> predecessors;
    std::vector<Node> reverse_frontier, reverse_next;
    std::vector<std::vector<Node>> buckets;
    uint32_t epoch=0;

public:
    FrontierSearch(const Graph& g,const HotIndex& idx,Search& baseline,bool jumps,Count limit=4096)
        :graph(g),index(idx),fallback(baseline),work_limit(limit),visited(g.n),predecessors(g.n) {
        if (!jumps) return;
        layers.reserve(std::count_if(idx.tables.begin(),idx.tables.end(),
                                    [](const auto& pair){return pair.second.h>0;}));
        for (const auto& pair:idx.tables) {
            const auto& table=pair.second;
            if (!table.h) continue;
            auto& layer=layers.emplace_back(Layer{table.root,table.h,{}});
            layer.nodes.reserve(std::count(table.values.begin(),table.values.end(),table.h));
            for (Node i=0;i<table.values.size();++i)
                if (table.values[i]==table.h) layer.nodes.push_back(table.dense?i:table.ids[i]);
        }
    }

    Count extra_bytes() const {
        Count bytes=layers.capacity()*sizeof(Layer);
        for (const auto& layer:layers) bytes+=layer.nodes.capacity()*sizeof(Node);
        return bytes;
    }

    void export_layers(std::ostream& out) const {
        for (const auto& layer:layers) {
            const uint64_t size=layer.nodes.size();
            out.write(reinterpret_cast<const char*>(&layer.root),sizeof(layer.root));
            out.write(reinterpret_cast<const char*>(&layer.radius),sizeof(layer.radius));
            out.write(reinterpret_cast<const char*>(&size),sizeof(size));
            if (size) out.write(reinterpret_cast<const char*>(layer.nodes.data()),size*sizeof(Node));
        }
    }

    Answer query(const Query& q,FrontierStats* stats=nullptr) {
        if (q.s==q.t || q.k<=0) return {q.s==q.t,'T',0};
        if (!graph.side[1].degree(q.s) || !graph.side[0].degree(q.t)) return {false,'F',0};
        if (++epoch==0) {
            std::fill(visited.begin(),visited.end(),Visit{});
            std::fill(predecessors.begin(),predecessors.end(),0);
            ++epoch;
        }
        // Complete reverse layers before fixing the forward horizon. Any
        // witness of length at most k reaches this ball by depth k-radius.
        const auto& incoming=graph.side[0];
        const auto& outgoing=graph.side[1];
        int limit=std::min<int64_t>(q.k,int64_t(graph.n)-1);
        Count scans=0;
        predecessors[q.t]=epoch;
        reverse_frontier.assign(1,q.t);
        int reverse_radius=0;
        for (;reverse_radius<std::min(2,limit/2);++reverse_radius) {
            Count work=0;
            for (Node u:reverse_frontier) work+=incoming.degree(u);
            if (work>256) break;
            reverse_next.clear();
            for (Node u:reverse_frontier)
                for (auto i=incoming.offsets[u];i<incoming.offsets[u+1];++i) {
                    Node v=incoming.neighbors[i];
                    ++scans;
                    if (predecessors[v]!=epoch) {
                        predecessors[v]=epoch;
                        reverse_next.push_back(v);
                    }
                }
            reverse_frontier.swap(reverse_next);
        }
        Count work=scans;
        auto finish_with_baseline=[&]() {
            if (stats) ++stats->fallbacks;
            auto answer=index.query(fallback,q);
            answer.scans+=scans;
            return answer;
        };
        int horizon=limit-reverse_radius;
        buckets.resize(size_t(horizon)+1);
        for (auto& bucket:buckets) bucket.clear();
        auto enqueue=[&](Node v,int depth) {
            auto& visit=visited[v];
            if (visit.epoch==epoch && visit.depth<=depth) return false;
            visit={epoch,depth};
            buckets[depth].push_back(v);
            return true;
        };
        enqueue(q.s,0);
        for (int depth=0;depth<=horizon;++depth) for (Node u:buckets[depth]) {
            if (visited[u].depth!=depth) continue;
            int remaining=limit-depth;
            if (predecessors[u]==epoch) return {true,'F',scans};
            if (depth==horizon) continue;
            int decision=index.decide(u,1,depth,remaining,q.t);
            if (decision>0) return {true,'U',scans};
            if (decision<0) continue;
            auto layer=std::lower_bound(layers.begin(),layers.end(),u,
                                      [](const Layer& l,Node v){return l.root<v;});
            if (layer!=layers.end() && layer->root==u && layer->radius<=horizon-depth) {
                work+=layer->nodes.size();
                if (work>work_limit) return finish_with_baseline();
                if (stats) {++stats->jumps; stats->probes+=layer->nodes.size();}
                for (Node v:layer->nodes) {
                    bool inserted=enqueue(v,depth+layer->radius);
                    if (stats) stats->enqueued+=inserted;
                }
                continue;
            }
            work+=outgoing.degree(u);
            if (work>work_limit) return finish_with_baseline();
            for (auto i=outgoing.offsets[u];i<outgoing.offsets[u+1];++i) {
                ++scans;
                enqueue(outgoing.neighbors[i],depth+1);
            }
        }
        return {false,'F',scans};
    }
};
}
