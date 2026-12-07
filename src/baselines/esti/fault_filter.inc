static size_t query_slots;

extern "C" size_t esti_fault_build(uint32_t nodes, uint32_t edges,
                                   const uint32_t* offsets_out, const uint32_t* neighbors_out,
                                   const uint32_t* offsets_in, const uint32_t* neighbors_in) {
    N=static_cast<int>(nodes);
    M=static_cast<int>(edges);
    rootN=leafN=0;
    const size_t slots=static_cast<size_t>(nodes)+1;
    edge=new int[slots+edges];
    redge=new int[slots+edges];
    ee=new int[slots];
    eb=new int[slots];
    ree=new int[slots];
    reb=new int[slots];
    size_t max_degree=0;
    for (uint32_t v=0;v<nodes;++v) {
        max_degree=std::max({max_degree,size_t(offsets_out[v+1]-offsets_out[v]),
                             size_t(offsets_in[v+1]-offsets_in[v])});
        if (offsets_out[v]==offsets_out[v+1]) {
            ++leafN; eb[v]=ee[v]=-1;
        } else {
            eb[v]=offsets_out[v]; ee[v]=offsets_out[v+1];
        }
        if (offsets_in[v]==offsets_in[v+1]) {
            ++rootN; reb[v]=ree[v]=-1;
        } else {
            reb[v]=offsets_in[v]; ree[v]=offsets_in[v+1];
        }
    }
    std::copy_n(neighbors_out,edges,edge);
    std::copy_n(neighbors_in,edges,redge);
    eb[nodes]=ee[nodes]=reb[nodes]=ree[nodes]=-1;
    visited=new bool[slots]();
    stk=new int[slots];
    roots=new int[slots];
    tmp_in_edges=new int[slots];
    DAG_X=new int[slots];
    link2root=new int[nodes/32+1]();

    /* upstream construction */

    delete[] visited;
    delete[] stk;
    delete[] roots;
    delete[] tmp_in_edges;
    delete[] DAG_X;
    delete[] instack;
    delete[] DFN;
    delete[] LOW;
    delete[] raw2DAG;
    delete[] DAG2raw_b;
    delete[] DAG2raw_e;
    delete[] DAG2raw;
    delete[] DAG_in_degree;
    delete[] EST_cnt;

    // Strictly decreasing hop limits bound the pending DFS siblings.
    query_slots=1+6*max_degree;
    tri_stk=new tri[query_slots];
    size_t bytes=sizeof(int)*(2*(slots+edges)+4*slots+nodes/32+1);
    bytes+=slots*sizeof(ESTI_index)+sizeof(EST_node);
    for (uint32_t v=0;v<nodes;++v) bytes+=in_degree(v)*sizeof(EST_node);
    for (uint32_t v=0;v<=nodes;++v)
        bytes+=ESTI[v].real_and_virtual_nodes[0].children_cnt*sizeof(EST_node*);
    return bytes;
}

extern "C" bool esti_fault_may_reach(int s, int t, int k) {
    if (reversed) std::swap(s,t);
    return ESTI_query(s,t,k);
}

extern "C" size_t esti_fault_workspace() { return query_slots*sizeof(tri); }
