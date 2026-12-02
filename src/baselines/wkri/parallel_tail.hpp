// Each worker uses the immutable label prefix. Within a wave, any shortest
// path through an earlier wave member marks the receiver's candidate dirty.
struct WaveScratch {
    std::vector<int> stamp,depth,queue,prefix_neighbor,root_leg;
    std::vector<char> dirty;
    int epoch=0;
    WaveScratch(size_t n,size_t hubs):stamp(n),depth(n),queue(n),prefix_neighbor(n),root_leg(hubs,INF),dirty(n){}

    void search(const Index& index,const std::vector<int>& ranks,int first,int r,int back,
                std::vector<std::pair<int,int>>& records) {
        const int root=index.order[r];++epoch;
        const auto& adj=back?index.in:index.out;
        const auto& opp=back?index.out:index.in;
        const auto& rows=back?index.out_labels:index.in_labels;
        const auto& source=back?index.in_labels[root]:index.out_labels[root];
        bool loaded=false;
        for(int v:adj[root])if(ranks[v]<first)prefix_neighbor[v]=epoch;
        stamp[root]=epoch;dirty[root]=false;depth[root]=0;queue[0]=root;
        int head=0,tail=1;
        while(head<tail) {
            int u=queue[head++],d=depth[u];
            if(ranks[u]<first)continue;
            bool covered=false;
            if(d==2) {
                for(int p:opp[u])if(prefix_neighbor[p]==epoch){covered=true;break;}
            } else if(d>=3) {
                if(!loaded) {
                    for(Cursor c(source);c.next() && c.rank<first;)root_leg[c.rank]=c.distance;
                    loaded=true;
                }
                for(Cursor c(rows[u]);c.next() && c.rank<first;)
                    if(root_leg[c.rank]<=d-c.distance){covered=true;break;}
            }
            if(covered)continue;
            bool dirty_path=dirty[u] || ranks[u]<r;
            if(!dirty_path)records.emplace_back(u,d);
            for(int v:adj[u]) {
                if(stamp[v]!=epoch) {
                    stamp[v]=epoch;depth[v]=d+1;dirty[v]=dirty_path;queue[tail++]=v;
                } else if(depth[v]==d+1 && dirty_path)dirty[v]=true;
            }
        }
        if(loaded)for(Cursor c(source);c.next() && c.rank<first;)root_leg[c.rank]=INF;
    }
};

void parallel_global_tail(Index& index,int first,int threads) {
    const auto ranks=root_ranks(index.out.size(),index.order);
    omp_set_dynamic(0);omp_set_num_threads(threads);
    std::vector<std::unique_ptr<WaveScratch>> storage(threads);
    #pragma omp parallel
    storage[omp_get_thread_num()]=std::make_unique<WaveScratch>(index.out.size(),index.order.size());
    int roots=index.order.size(),wave=8*threads;
    using Records=std::vector<std::pair<int,int>>;
    std::vector<Records> staged(2*wave);
    for(int begin=first;begin<roots;begin+=wave) {
        int count=std::min(wave,roots-begin);
        #pragma omp parallel for schedule(dynamic,1)
        for(int task=0;task<2*count;++task) {
            int r=begin+task/2,back=task%2;
            staged[task].clear();
            storage[omp_get_thread_num()]->search(index,ranks,begin,r,back,staged[task]);
        }
        for(int task=0;task<2*count;++task) {
            int r=begin+task/2;auto& rows=task%2?index.out_labels:index.in_labels;
            for(auto [u,d]:staged[task])rows[u].append(r,d);
            index.entries+=staged[task].size();
        }
        if((begin-first)%16384==0 || begin+count==roots)
            std::cerr<<"wave_roots="<<begin+count<<"/"<<roots<<" entries="<<index.entries<<"\n";
    }
}
