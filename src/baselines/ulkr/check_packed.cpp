#include "packed_lower.hpp"
#include <random>
int main() {
    std::mt19937 rng(2026);
    for(int i=0;i<12;++i) {
        unsigned n=64+i*8;
        std::vector<std::pair<khop::Node,khop::Node>> edges;
        for(unsigned s=0;s<n;++s) for(unsigned t=0;t<n;++t)
            if(rng()%(i+4)==0) edges.emplace_back(s,t);
        khop::Graph graph(n,edges);
        ulkr::TwoHop scalar(graph,ulkr::degree_order(graph),10);
        auto packed=ulkr::packed_lower(graph,2);
        for(int d=0;d<2;++d) for(unsigned v=0;v<n;++v)
            if(scalar.rows[d][v].bytes!=packed.rows[d][v].bytes)
                throw std::logic_error("packed/scalar ordered row differs");
    }
    std::cout<<"12 directed graphs: all packed and scalar lower-label rows byte-identical\n";
}
