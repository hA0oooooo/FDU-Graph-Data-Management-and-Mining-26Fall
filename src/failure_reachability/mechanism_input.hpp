#pragma once

#include "algorithm.hpp"

namespace failure_reach {
// Each vertex retains its tree path. Replacing a lateral arc by a forward
// arc changes shortest predecessor support while preserving the edge count.
inline Graph layered(Node width, const std::string& pattern) {
    if (width < 2 || (pattern!="lateral" && pattern!="forward" &&
                      pattern!="early" && pattern!="late"))
        throw std::invalid_argument("unsupported layered graph");
    std::vector<std::pair<Node,Node>> edges;
    for (Node i=0; i<width; ++i) {
        edges.emplace_back(0,1+i);
        for (int layer=1; layer<max_hops; ++layer) {
            Node u=1+(layer-1)*width+i;
            Node neighbor=1+(layer-1)*width+(i+1)%width;
            bool forward=pattern=="forward" || (pattern=="early" && layer<=2) ||
                         (pattern=="late" && layer>=4);
            edges.emplace_back(u,u+width);
            edges.emplace_back(u,neighbor+(forward?width:0));
        }
    }
    std::sort(edges.begin(),edges.end());
    return Graph(1+width*max_hops,edges);
}

}
