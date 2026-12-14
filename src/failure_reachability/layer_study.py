"""Run source-local cold sessions with frozen samples and independent answers."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import os
import json
from adaptive_run import SRC,OUT,old_flows,fresh_flows,digest,load,records

ROOT=Path('cache/failure-reachability/layer')
FLAGS='-O3 -std=c++20 -Wall -Wextra -Werror'.split()

def compile_exe(name,src,*extra):
    binary=ROOT/name
    args=['g++',*FLAGS,*extra,SRC/src]
    subprocess.run([*args,'-o',binary],check=True)
    deps=subprocess.check_output([*args,'-MM'],text=True).replace(chr(92)+'\n',' ').split()[1:]
    return dict(compiler=subprocess.check_output(['g++','-dumpfullversion'],text=True).strip(),
                flags=FLAGS+list(extra),binary=digest(binary),
                code={str(Path(f).resolve().relative_to(Path.cwd())):digest(Path(f)) for f in deps+[__file__]})

def jobs():
    graphs,new=fresh_flows()
    _,old=old_flows()
    expected={(x['graph'],x['source'],x['profile']):x['sha256'] for x in load(OUT/'development.json')['streams']}
    for g,s,_,root,ps in old:
        for p in ps: assert digest(root/(p+'.tsv'))==expected[g,s,p]
    for g,c in graphs.items():assert digest(Path('dataset/prepared')/(g+'.edges'))==c['sha256']
    return graphs,new+old

def batch(action,cpus):
    graphs,flows=jobs()
    opts=['-DCHECK_ONLY'] if action=='truth' else []
    meta=compile_exe(action,'layer_trace.cpp',*opts)
    dest=ROOT/('receipts' if action=='truth' else 'traces')
    dest.mkdir(exist_ok=True)
    def work(job):
        g,s,split,root,ps=job
        if action=='truth':ps=[*ps,'warm']
        path=dest/f'{g}-{s}.tsv'
        with path.with_suffix('.part').open('w') as f:
            subprocess.run([ROOT/action,str(graphs[g]['nodes']),f'dataset/prepared/{g}.edges',
                            g,split,str(s),root,*ps],stdout=f,check=True)
        path.with_suffix('.part').replace(path)
        return path
    if action!='truth':
        flows=[j for j in flows if j[2]!='stress']
        if action=='cases':flows=[j for j in flows if j[1] in (472626,480288)]
    results=pool(work,flows,cpus)
    meta['files']={p.name:digest(p) for p in results}
    (ROOT/(action+'.json')).write_text(json.dumps(meta,indent=2)+'\n')
    print(action,len(results))

def pool(fn,items,cpus):
    import threading
    from queue import Queue
    pins=Queue()
    assert set(cpus)<=os.sched_getaffinity(0)
    assert len({Path(f'/sys/devices/system/cpu/cpu{i}/topology/thread_siblings_list').read_text() for i in cpus})==len(cpus)
    for cpu in cpus:pins.put(cpu)
    def init():os.sched_setaffinity(threading.get_native_id(),[pins.get()])
    with ThreadPoolExecutor(len(cpus),initializer=init) as executor:
        return list(executor.map(fn,items))

from statistics import median, geometric_mean as geo

FIX=[f'f{h}{b}{c}' for h in range(7) for b in 'bx' for c in '01']
CAND=['p310','p340','p410','p440']
COLUMNS="graph split source profile method round n build first replay bytes h work p95 worst peak".split()
LENS=(4,16,64,256)
def measure(stage,cpus,meta,flows,choice):
    dest=ROOT/stage
    dest.mkdir(exist_ok=True)
    def task(job):
        g,s,split,root,profile,methods=job
        stream=root/(profile+'.tsv')
        file=dest/f'{g}-{s}-{profile}.tsv'
        cmd=['prlimit','--as=8589934592','--',ROOT/'bench',str(meta[g]['nodes']),
             f'dataset/prepared/{g}.edges',str(s),stream,'full' if stage=='native' else profile,*methods]
        data=subprocess.check_output(cmd,text=True)
        n=len(stream.read_text().splitlines())-1
        lens={n}|({l for l in LENS if l<n} if profile=='sample' and stage!='native' else set())
        expected={(m,r,k) for m in methods for r in range(7 if profile=='wiki' else 5) for k in lens}
        lines=[]
        for line in data.splitlines():
            m,r,k,*rest=line.split()
            expected.remove((m,int(r),int(k)))
            lines.append('\t'.join([g,split,str(s),profile,line])+'\n')
        assert not expected
        file.write_text(''.join(lines))
        return dict(graph=g,source=s,split=split,profile=profile,n=n,input=digest(stream),arms=methods)
    queue=[]
    for g,s,split,root,ps in flows:
        for p in ps:
            methods=choice(g,s,split,p)
            if methods:queue.append((g,s,split,root,p,list(dict.fromkeys(methods))))
    print(stage,len(queue),flush=True)
    info=pool(task,queue,cpus)
    path=ROOT/(stage+'.tsv')
    with path.open('w') as o:
        print(*COLUMNS,sep='\t',file=o)
        for g,s,_,_,p,_ in queue:o.write((dest/f'{g}-{s}-{p}.tsv').read_text())
    (ROOT/(stage+'.json')).write_text(json.dumps(dict(inputs=info,data=digest(path),
        binary=digest(ROOT/'bench'),workers=len(cpus)),indent=2)+'\n')

def run_stage(stage,cpus):
    graphs,flows=jobs()
    if stage=='screen':
        meta=compile_exe('bench','layer_eval.cpp')
        (ROOT/'bench.json').write_text(json.dumps(meta,indent=2)+'\n')
        def choice(g,s,split,p):
            if p=='sample' and split in ('tune','validation'):
                return FIX+CAND+['front','bare','sparse']
    else:
        assert digest(ROOT/'bench')==load(ROOT/'bench.json')['binary']
        choice=stage_choice(stage)
    measure(stage,cpus,graphs,flows,choice)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action')
    parser.add_argument('--cores',type=int,default=32)
    args=parser.parse_args()
    if args.action not in ('verify','audit'):ROOT.mkdir(exist_ok=True,parents=True)
    cpus=list(range(args.cores))
    if args.action in ('diagnose','cases','truth'):batch(args.action,cpus)
    elif args.action in ('audit','verify','collect'):
        audit(args.action=='collect')
    else:run_stage(args.action,cpus)

def panel(stage):
    result=defaultdict(dict)
    for x in records(ROOT/(stage+'.tsv')):
        bucket=result[x['graph'],x['split'],int(x['source']),x['profile']]
        key=x['method'],int(x['n']),int(x['round'])
        assert key not in bucket
        bucket[key]=int(x['build'])+int(x['first'])
    return result

def get(a,m,r,short):
    n=a['length']
    if not short:return a[m,n,r]
    return sum(a[m,min(k,n),r] for k in LENS)/4

def lengths(data):
    for a in data.values():a['length']=max(k[1] for k in a)
    return data

def best(rows,arms,short):
    return min(arms,key=lambda m:geo(median(get(a,m,r,short) for r in range(5)) for a in rows))

def static(data,short):
    return {g:best([a for (gg,p,s,_),a in data.items() if gg==g and p=='validation'],FIX,short)
            for g in sorted({k[0] for k in data})}

def score(data,split,cmp,method,short):
    ratios=[median(get(a,cmp[g] if isinstance(cmp,dict) else cmp,r,short)/get(a,method,r,short) for r in range(5))
            for (g,p,s,f),a in data.items() if p==split and f=='sample']
    return round(geo(ratios),5),sum(t>1 for t in ratios)

def assess(data,split,ref,methods):
    return {m:[score(data,split,ref[j],m,j) for j in (0,1)] for m in methods}

def prior():
    data=lengths(panel('screen'))
    refs=[static(data,j) for j in (0,1)]
    scores=assess(data,'tune',refs,CAND)
    return refs,scores

def stage_choice(stage):
    ref,_=prior()
    def levels(g):
        return list(dict.fromkeys(x[g] for x in ref))
    if stage=='start':
        return lambda g,s,t,p:levels(g)+['p410','p411','p412'] if t=='tune' else []
    if stage=='choose':
        return lambda g,s,t,p:levels(g)+['p411','p412'] if t=='validation' else []
    if stage=='protect':
        def protect(g,s,t,p):
            if t=='stress' or (p=='sample' and t=='validation'):
                return levels(g)+['p412','p412z','r412-16','r412-64','dag','front','sparse','p912']
        return protect
    if stage=='delay':
        return lambda g,s,t,p: [m+d for m in levels(g) for d in ('','l','d')] if t=='tune' else []
    if stage=='native':
        return lambda g,s,t,p:['p412','direct','fused','subtree','snapshot','dag','bfs','bi','witness','sparse'] if t=='new' and p=='sample' else []
    if stage=='review':
        layers,refs=reference()
        return lambda g,s,t,p:controls(g,s,layers,refs)+CHECK if t=='new' and p=='sample' else []
    if stage=='profiles':
        return lambda g,s,t,p:levels(g)+['p412','front','p912','p410','sparse','r412-64','p012'] if t=='new' and p in ('paired','shared','drift') else []
    if stage=='fault':
        return lambda g,s,t,p:['p412','ball','lru'] if t=='new' and p in ('shared','drift') else []
    raise ValueError(stage)

def reference():
    a=lengths(panel('screen'))
    d=lengths(panel('delay'))
    layers={}
    for pool in (load(OUT.parent/'threshold/sources.json'),load(OUT/'inputs.json')['graphs']):
        for g,x in pool.items():
            for y in x['selected']:layers[g,y['source']]=y['layer']
    refs={}
    for j in (0,1):
        maps=static(a,j)
        global_arm=best([x for k,x in a.items() if k[1]=='validation'],FIX,j)
        for g,m in maps.items():
            delayed=best([x for k,x in d.items() if k[0]==g],[m+x for x in ('','l','d')],j)
            for l in ('low','high'):
                cohort=[x for k,x in a.items() if k[0]==g and layers[g,k[2]]==l]
                assert len(cohort)==4
                refs[g,l,j]=dict(graph=m,global_fixed=global_arm,degree=best(cohort,FIX,j),delayed=delayed)
    return layers,refs

def controls(g,s,layers,refs):
    a=refs[g,layers[g,s],0]
    b=refs[g,layers[g,s],1]
    h=a['graph'][1]
    extra=['p91'+h,'r91'+h+'-16','r91'+h+'-64']
    return list(a.values())+list(b.values())+extra
CHECK=['p412','front','bare','p410','p411','p412i','p012','p112','p212','p312','p912','p912z',
       'p412z','r412-16','r412-64','sparse']

import random
import math
import csv
import gzip
import tempfile
import shutil
import io
from collections import Counter

STAGES='screen start choose delay protect native review profiles fault'.split()
def tail():
    rows=defaultdict(dict)
    for x in records(ROOT/'protect.tsv'):
        if x['profile']=='wiki':
            rows[x['source'],x['method']][int(x['round'])]=int(x['p95'])
    stats={}
    for (s,m),x in rows.items():
        ratios=[x[i]/rows[s,'dag'][i] for i in range(7)]
        stats.setdefault(s,{})[m]=[round(ratios[0],5),round(median(ratios),5)]
    assert set(stats)=={'784915','45938'}
    return stats

def selected():
    ref,screen=prior()
    start=assess(lengths(panel('start')),'tune',ref,['p410','p411','p412'])
    choose=assess(lengths(panel('choose')),'validation',ref,['p411','p412'])
    protect=assess(lengths(panel('protect')),'validation',ref,['p412','p412z','r412-16','r412-64'])
    def top(scores):
        return max(scores,key=lambda m:min(pair[0] for pair in scores[m]))
    assert top(screen)=='p410' and top(start)=='p412' and top(choose)=='p412'
    return dict(screen=screen,start=start,choose=choose,protect=protect,wiki=tail(),candidate='p412')

def interval(cells):
    rng=random.Random(84273)
    groups=[[math.log(x) for x in arr] for arr in cells.values()]
    assert len(groups)==14 and all(len(arr)==4 for arr in groups)
    result=sorted(math.exp(sum(sum(rng.choices(arr,k=4)) for arr in groups)/56) for _ in range(10000))
    return [round(result[i],6) for i in [249,9749]]

def per_graph():
    layers,refs=reference()
    lengths_by_source={(x['graph'],x['source']):x['n'] for x in
                       load(OUT/'confirmation.json')['streams'] if x['profile']=='sample'}
    detail=[]
    for stage in ('review','native'):
        table=defaultdict(list)
        for x in records(ROOT/(stage+'.tsv')):
            g,s,m,n=x['graph'],int(x['source']),x['method'],int(x['n'])
            if n!=lengths_by_source[g,s]:continue
            labels=[m] if stage=='native' or m in CHECK else []
            if stage=='review':
                labels.extend(name for name,arm in refs[g,layers[g,s],0].items() if m==arm)
            for name in labels:table[g,s,name].append(x)
        for g,s,name in sorted(table):
            rows=table[g,s,name]
            candidate=table[g,s,'p412']
            assert len(rows)==5 and sorted(int(x['round']) for x in rows)==list(range(5))
            def total(x):return int(x['build'])+int(x['first'])
            def med(f):return median(int(x[f]) for x in rows)
            n=int(rows[0]['n'])
            ref={x['round']:x for x in candidate}
            ratio=median(total(x)/total(ref[x['round']]) for x in rows)
            detail.append(dict(stage=stage,graph=g,source=s,method=name,arm=rows[0]['method'],n=n,
                 ratio=round(ratio,6),total_ns=median(total(x) for x in rows),init_ns=med('build'),
                 first_ns=med('first'),replay_ns=med('replay'),bytes=med('bytes'),
                 peak_kib=max(int(x['peak']) for x in rows),depth=med('h'),work=med('work')))
    by=defaultdict(list)
    for x in detail:by[x['stage'],x['graph'],x['method']].append(x)
    result=[]
    for (stage,g,m),rows in sorted(by.items()):
        assert len(rows)==8
        def field(key):return median(z[key] for z in rows)
        result.append(dict(stage=stage,graph=g,method=m,ratio=round(geo(z['ratio'] for z in rows),5),
               wins=sum(x['ratio']>1 for x in rows),init_us=field('init_ns')/1000,
               session_us=field('total_ns')/1000,bytes=field('bytes'),peak_kib=field('peak_kib'),
               first_ns_per_query=round(median(x['first_ns']/x['n'] for x in rows),3),
               replay_ns_per_query=round(median(x['replay_ns']/x['n'] for x in rows),3)))
    for x in result:
        for f in ('first_ns_per_query','replay_ns_per_query'):
            x[f+'_pareto']=int(not any(y['stage']==x['stage'] and y['graph']==x['graph']
                 and y['bytes']<=x['bytes'] and y[f]<=x[f] and (y[f]<x[f] or y['bytes']<x['bytes'])
                 for y in result))
    return detail,result

def as_table(rows):
    output=io.StringIO()
    writer=csv.DictWriter(output,list(rows[0]),delimiter='\t',lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()

def evaluate():
    summary=selected()
    layers,refs=reference()
    summary['static']={f'{g}/{l}/{j}':v for (g,l,j),v in refs.items()}
    output=[]
    for stage in ['review','native','profiles','fault']:
        data=lengths(panel(stage))
        ratios=defaultdict(list)
        for (g,split,s,p),a in data.items():
            assert split=='new'
            layer=layers[g,s]
            for j in (range(2) if stage=='review' else range(1)):
                methods={m:m for m in set(k[0] for k in a if k!='length')}
                if stage=='review':
                    methods={m:m for m in CHECK}
                    methods.update(refs[g,layer,j])
                    h=refs[g,layer,0]['graph'][1]
                    methods.update(fixed_same='p91'+h,fixed16='r91'+h+'-16',fixed64='r91'+h+'-64')
                if stage=='profiles':
                    methods={m:m for m in methods if not m.startswith('f') or m=='front'}
                    methods['graph']=refs[g,layer,0]['graph']
                for label,m in methods.items():
                    v=[get(a,m,r,j)/get(a,'p412',r,j) for r in range(5)]
                    ratios['unknown' if j else p,label].append((g,layer,s,median(v),
                          median(get(a,m,r,j) for r in range(5)),sum(x>1 for x in v)))
        for (p,label),rows in sorted(ratios.items()):
            groups=defaultdict(list)
            strata=defaultdict(list)
            for g,l,s,z,_,_ in rows:
                groups[g].append(z)
                strata[g,l].append(z)
            values={g:geo(a) for g,a in sorted(groups.items())}
            ratio=geo(values.values())
            output.append(dict(stage=stage,profile=p,method=label,sources=len(rows),ratio=round(ratio,6),
                   wins=sum(r[3]>1 for r in rows),allround=sum(r[5]==5 for r in rows),
                   median_ratio=round(median(r[3] for r in rows),6),
                   median_us=round(median(r[4] for r in rows)/1e3,4),
                   total_ms=round(sum(r[4] for r in rows)/1e6,4)))
            if stage=='review' and label in ('graph','degree','delayed','global_fixed','front','p012'):
                loo=[geo(v for g,v in values.items() if g!=a) for a in values]
                info=dict(ratio=round(ratio,6),ci=interval(strata),loo=[min(loo),max(loo)],
                     graphs=values,without=geo(v for g,v in values.items() if g not in ('email-Eu-core','wiki-Talk')))
                summary.setdefault(p,{})[label]=info
    f,u=[summary[p]['graph']['ratio'] for p in ('sample','unknown')]
    passed=all(max(d['p412'])<10 for d in summary['wiki'].values())
    summary['gate']=dict(full=f,unknown=u,tails=passed,
                         advance=max(f,u)>=1.05 and min(f,u)>=.95 and passed)
    return summary,output

def inputs():
    return {(x['graph'],x['source'],x['profile']):x for pool in ['development','confirmation']
            for x in load(OUT/(pool+'.json'))['streams']}

def archive():
    index=inputs()
    assert len(index)==390
    meta=load(ROOT/'bench.json')
    meta['code'].pop(str(SRC/'layer_study.py'))
    meta['analysis']=digest(Path(__file__))
    meta['fixtures']={f:digest(Path(f)) for f in ['tests/failure_layer.cpp','tests/failure_race.cpp']}
    meta['plan_sha256']='9269f11a8b5aa4192f8697fb7d930ddf012faa3dbe1e6613db83071a19d19ef2'
    meta.update(stages={},threads=1,limit_gib=8)
    for name in ('diagnose','truth'):
        x=load(ROOT/(name+'.json'))
        x['code'].pop(str(SRC/'layer_study.py'))
        meta[name]=x
    truth=[]
    for f,sha in sorted(meta['truth']['files'].items()):
        receipt=ROOT/'receipts'/f
        assert digest(receipt)==sha
        for line in receipt.read_text().splitlines():
            g,s,p,n=line.split()
            truth.append((g,int(s),p,int(n)))
    assert {(g,s,p) for g,s,p,n in truth}==set(index)
    assert len(truth)==len(index) and len(set(truth))==len(index)
    assert all(index[g,s,p]['n']==n for g,s,p,n in truth)
    meta['verified_positions']=sum(t[-1] for t in truth)
    for stage in STAGES:
        x=load(ROOT/(stage+'.json'))
        assert digest(ROOT/(stage+'.tsv'))==x['data'] and x['binary']==meta['binary']
        for j in x['inputs']:
            a=index[j['graph'],j['source'],j['profile']]
            assert (j['n'],j['input'],j['split'])==(a['n'],a['sha256'],a['split'])
        meta['stages'][stage]=x
    raw=OUT/'layer-rounds.tsv.gz'
    with raw.open('wb') as target,gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0) as stream:
        stream.write(('stage\t'+'\t'.join(COLUMNS)+'\n').encode())
        for stage in STAGES:
            for line in (ROOT/(stage+'.tsv')).read_bytes().splitlines(keepends=True)[1:]:
                stream.write(stage.encode()+b'\t'+line)
    meta['raw']=digest(raw)
    (OUT/'layer-protocol.json').write_text(json.dumps(meta,separators=(',',':'))+'\n')

def unpack(path,meta):
    raw=OUT/'layer-rounds.tsv.gz'
    assert digest(raw)==meta['raw']
    for item in (meta,meta['diagnose'],meta['truth']):
        for name,h in item['code'].items():assert digest(Path(name))==h,name
    assert digest(Path(__file__))==meta['analysis']
    for f,h in meta['fixtures'].items():assert digest(Path(f))==h
    flows=inputs()
    assert sum(v['n'] for v in flows.values())==meta['verified_positions']
    expected=set()
    for stage,x in meta['stages'].items():
        assert x['binary']==meta['binary']
        for j in x['inputs']:
            g,s,p,n=j['graph'],j['source'],j['profile'],j['n']
            a=flows[g,s,p]
            assert (n,j['input'],j['split'])==(a['n'],a['sha256'],a['split'])
            lens={n}|({k for k in LENS if k<n} if p=='sample' and stage!='native' else set())
            for m in j['arms']:
                for l in lens:
                    for r in range(7 if p=='wiki' else 5):
                        key=stage,g,j['split'],s,p,m,r,l
                        assert key not in expected
                        expected.add(key)
    writers={stage:(path/(stage+'.tsv')).open('w') for stage in STAGES}
    for f in writers.values():print(*COLUMNS,sep='\t',file=f)
    count=len(expected)
    trajectory={}
    with gzip.open(raw,'rt') as f:
        assert f.readline().split()==['stage',*COLUMNS]
        for line in f:
            stage,data=line.split('\t',1)
            g,t,s,p,m,r,n,b,q,rep,sz,d,w,p95,worst,rss=data.split()
            expected.remove((stage,g,t,int(s),p,m,int(r),int(n)))
            assert int(q)>0 and int(b)>=0 and int(rss)>0 and 0<=int(w)<=65536
            assert (int(rep)>0 if p!='wiki' else int(worst)>=int(p95)>0)
            key=g,s,p,m,n
            assert trajectory.setdefault(key,(d,w))==(d,w),key
            writers[stage].write(data)
    for f in writers.values():f.close()
    assert not expected
    for stage in STAGES:assert digest(path/(stage+'.tsv'))==meta['stages'][stage]['data']
    print('full round coverage',count,meta['verified_positions'],'positions')

def audit(collect=False):
    global ROOT
    import layer_diagnosis
    if collect:archive()
    prev=ROOT
    with tempfile.TemporaryDirectory() as tmp:
        ROOT=Path(tmp)
        try:
            unpack(ROOT,load(OUT/'layer-protocol.json'))
            for stage in STAGES:
                if stage!='delay':layer_diagnosis.compare_online(ROOT/(stage+'.tsv'))
            info,rows=evaluate()
            sources,graphs=per_graph()
            print('advance',info['gate'])
            for name,text in [('layer-study.json',json.dumps(info,indent=2,sort_keys=True)+'\n'),
                              ('layer-comparison.tsv',as_table(rows)),('layer-sources.tsv',as_table(sources)),
                              ('layer-graphs.tsv',as_table(graphs))]:
                if collect:(OUT/name).write_text(text)
                else:assert (OUT/name).read_text()==text,name
        finally:ROOT=prev

if __name__=='__main__':main()
