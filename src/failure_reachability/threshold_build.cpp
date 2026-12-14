#include <sstream>
#include "change_snapshots.hpp"
#include "../baselines/failure/fused_repair.hpp"
#include "../baselines/failure/subtree.hpp"
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>
#include <iostream>
#include <bit>

using namespace failure_reach;
using Clock=std::chrono::steady_clock;

void measure(const Graph& g,const std::vector<Node>& roots,int h,int round,int method) {
    const char* name[]={"direct","fused","subtree","snapshot"};
    std::vector<RankRow> rows;
    RankBuildStats rank;
    uint64_t boundary=0,tight=0,repair=0;
    auto start=Clock::now();
    if(method==0){
        RankBuilder builder(g);
        for(Node s:roots) rows.push_back(round<0?builder.build<true,false,false,true>(s,h,&rank):builder.build(s,h));
    } else if(method==1){
        FusedRepair builder(g);
        for(Node s:roots){
            fault_baseline::SupportRepairStats a{};
            rows.push_back(builder.build(s,h,3,round<0?&a:nullptr));
            boundary+=a.boundary_scans;
            tight+=a.tight_edges;
            repair+=a.repair_scans;
        }
    } else if(method==2){
        for(Node s:roots){
            std::vector<Node> reached;
            auto table=fault_baseline::SubtreeSSRP(g,s,h).build(&reached);
            rows.push_back(encode_replacements(g,s,table,reached,h));
        }
    } else for(Node s:roots) rows.push_back(Snapshots(g,s,h).encode(g,s,h));
    auto ns=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
    rusage ru{};
    getrusage(RUSAGE_SELF,&ru);
    uint64_t bytes=0,ball=0,last=0,active=0,scans=0,incoming=0;
    for(auto& row:rows){
        bytes+=row.bytes()+sizeof(row);
        if(round>=0)continue;
        for(Node v=0;v<g.n;++v){
            auto m=row.lookup(v);
            if(!m)continue;
            ++ball;
            if(m->first==h){++last;continue;}
            unsigned layers=0;
            for(int i=0;i<m->size;++i)if(m->last[i]+1<h)layers|=1u<<m->last[i];
            uint64_t a=1+std::popcount(layers);
            active+=a;
            scans+=a*g.side[1].degree(v);
            incoming+=uint64_t(m->size)*g.side[0].degree(v);
        }
    }
    if(round<0 && method==0)assert(active==rank.active && scans==rank.scans);
    if(round<0 && method==1)assert(incoming==boundary);
    std::cout<<(roots.size()==1?std::to_string(roots[0]):"batch")<<'\t'<<h<<'\t'<<round<<'\t'
             <<name[method]<<'\t'<<ns<<'\t'<<bytes<<'\t'<<ru.ru_maxrss<<'\t'
             <<(round<0?canonical(rows):0)<<'\t'<<ball<<'\t'<<last<<'\t'<<active<<'\t'
             <<scans<<'\t'<<incoming<<'\t'<<tight<<'\t'<<repair<<std::endl;
}

int main(int argc,char** argv){
    auto graph=Graph::load(std::stoul(argv[1]),argv[2]);
    for(int arg=3;arg<argc;++arg){
        std::vector<Node> roots;
        std::istringstream ids(argv[arg]);
        for(std::string id;std::getline(ids,id,',');)roots.push_back(std::stoul(id));
        for(int h:{6,2,4}){
            if(roots.size()>1 && h!=6)continue;
            for(int r=-1;r<5;++r)for(int j=0;j<4;++j){
                auto pid=fork();
                if(!pid){
                    measure(graph,roots,h,r,(j+r+1+roots.front())%4);
                    _exit(0);
                }
                int status;
                if(pid<0 || waitpid(pid,&status,0)!=pid || status)return 1;
            }
        }
    }
}
