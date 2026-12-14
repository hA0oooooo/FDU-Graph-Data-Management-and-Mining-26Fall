#pragma once
#include "radius.hpp"
#include "rank.hpp"
#include <chrono>
#include <iostream>
#include <sstream>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

using namespace failure_reach;
using Clock=std::chrono::steady_clock;
using Time=int64_t;
Time elapsed(Clock::time_point start){
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
}

struct Stream {
    std::vector<Query> q;
    std::vector<uint8_t> truth;
    Stream(const Graph& g,Node source,const std::string& path){
        std::ifstream f(path);
        std::string header;
        std::getline(f,header);
        Query x;
        int d,r;
        const auto& out=g.side[1];
        while(f>>x.s>>x.t>>x.k>>x.failed>>x.u>>x.v>>d>>r){
            if(x.s!=source || x.t>=g.n || x.k<0 || x.k>6 || r<d || x.u>=g.n ||
               x.failed<out.offsets[x.u] || x.failed>=out.offsets[x.u+1] ||
               out.neighbors[x.failed]!=x.v)throw std::runtime_error("invalid input");
            q.push_back(x);
            truth.push_back(r<=x.k);
        }
        if(!f.eof())throw std::runtime_error("invalid flow");
    }
};
