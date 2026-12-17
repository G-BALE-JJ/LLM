"""Offline overlap study on a frozen one-layer graph and simulator."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys

from campaign import ROOT, SHAPES, setup, run, read, write, digest, plan_files, accepted
from tu_l1 import Frozen, settings
from compiler import Compiled
from graph import Dependencies, require
from ordering import ffn_placement

BASE = ROOT/'experiment/results/tu_l1_20261217_01'
MODE = 'split+seam'


def advance_qk(graph, depth):
    """Pull one or two ready scores into the gap before PV. Preserve SFU order."""
    positions = defaultdict(list)
    for i,t in enumerate(graph.tasks):
        if t[3]==1 and t[16] in (1,2):
            positions[t[1]].append(i)
    before=defaultdict(list)
    pulled=set()
    for slots in positions.values():
        seq=slots.copy()
        j=0
        while j<len(seq):
            if graph.tasks[seq[j]][16]!=2:
                j+=1
                continue
            end=j+1
            while end<len(seq) and graph.tasks[seq[end]][16]==2:
                end+=1
            stop=end
            while stop<min(end+depth,len(seq)) and graph.tasks[seq[stop]][16]==1:
                # Cross only PV and intervening SFU work, never a two-lane fence.
                if any(t[1]==graph.tasks[seq[stop]][1] and t[3] not in (1,2,4)
                       for t in graph.tasks[slots[j]:slots[stop]]):
                    break
                stop+=1
            before[seq[j]].extend(seq[end:stop])
            pulled.update(seq[end:stop])
            j=stop
    order=[]
    for i in range(len(graph.tasks)):
        order.extend(before.get(i,()))
        if i not in pulled:
            order.append(i)
    inverse={old:new for new,old in enumerate(order)}
    for i,edges in enumerate(graph.edges):
        require(all(inverse[j]<inverse[i] for j in edges), f'Illegal order {i}')
    return order


def compile_case(base, shape, flags):
    model=Compiled(base/'graphs'/shape,'joint+role')
    if 'lead' in flags or 'two' in flags:
        order=advance_qk(model.graph, 2 if 'two' in flags else 1)
        inverse={i:j for j,i in enumerate(order)}
        model.tasks=[model.tasks[i] for i in order]
        model.order=[model.order[i] for i in order]
        model.graph=Dependencies(model.tasks,model.storage,model.workers)
        model.graph.check_coverage(model.config,{})
        model.proof['qk_moves']=sum(i!=j and model.tasks[i][3]==1 and model.tasks[i][16]==1
                                    for i,j in enumerate(order))
        # Insertions also renumber intervening SFU tasks.
        for tile in model.tiles:
            tile['writer']=inverse[tile['writer']]
            tile['wo']=[inverse[i] for i in tile['wo']]
            require(model.graph.users[tile['writer'],0]==set(tile['wo']), 'Wo readers')
    if 'keep' in flags:
        model.skip_residency=ffn_placement(model.graph,{'ffn'})
    if 'tail' in flags or 'drop' in flags:
        # Single-reader Down uses four pairs per A window. Compare retaining
        # the first blocked pair with making space for the last producer.
        for i,t in enumerate(model.tasks):
            if t[3]!=1 or t[7:10]!=[64,512,2048]:
                continue
            s=model.storage.find(t[6])
            if not s['name'].endswith(('.gate','.up')) or s['rs']!=1024:
                continue
            if not any(model.tasks[j][7:10]==[64,2048,8192] for j in model.graph.users[
                    min(model.graph.users[i,0]),0]):
                continue
            pair=((t[6]-s['address'])//65536)%16
            if pair==8:
                model.skip_residency.add(i)
            if pair==15 and 'tail' in flags:
                model.skip_residency.discard(i)
    # Diagnostic factorial experiment. The last finishing Down pair in
    # the baseline is 12/13. Independently vary one Gate per member.
    for w,flag in ((12,'leader'),(13,'peer')):
        if flag not in flags:
            continue
        gates=[i for i,t in enumerate(model.tasks) if t[1]==w and t[3]==1 and
               model.storage.name(t[6]).endswith('.gate') and t[7:10]==[64,512,2048]]
        require(len(gates)==16 and model.config['prompt']==1024,'Expected full Gate owner')
        i=gates[4]
        require((i in model.skip_residency)==(w==12),'Unexpected control')
        model.skip_residency.symmetric_difference_update({i})
    model.proof['experiment_flags']=sorted(flags)
    model.proof['static_ffn_spills']=len(model.skip_residency)
    return model


def one(work, base, case):
    shape,policy=case.split(':')
    flags=set(policy.split('+'))
    require(shape in SHAPES and flags <= {'base','lead','two','keep','tail','drop','dma','trace','leader','peer'},case)
    require(len(flags & {'lead','two'})<=1 and len(flags & {'keep','tail','drop'})<=1,case)
    setup(work)
    os.environ.update(settings(MODE))
    ref=base/'runs'/(shape+'-'+MODE)
    meta=read(ref/'complete.json')
    src=base/'inputs'/shape
    frozen=Frozen(src,MODE)
    require(frozen.hashes==meta['inputs'],'Wrong frozen graph')
    prov=read(ref/'provenance.json')
    libs=[Path(p) for p in prov['library_paths']]
    for name,h in prov['sha256'].items():
        if name.endswith(('.so','.cc','.h','.yaml','.sv')):
            require(digest(ROOT/name)==h,'Hardware changed: '+name)
    run.build=lambda:libs[0]
    run.network_libraries=lambda:libs[1:]
    model=frozen
    if flags & {'leader','peer'}:
        require(flags <= {'leader','peer','dma'}, 'Isolate paired decisions')
    if flags & {'lead','two','keep','tail','drop','leader','peer'}:
        model=compile_case(base,shape,flags)
        model.config['tu_schedule']=settings(MODE)
        model.layouts=[]  # Frozen joint+role already contains this exact packed oracle.
        model.source=src
        require(model.manifest['checks']==frozen.manifest['checks'],'Unexpected oracle layout')
    if 'dma' in flags:
        model.config['persistent_weights']=2
    if 'trace' in flags:
        model.config['ltcm_down_trace']=True
    out=work/'runs'/case.replace(':','-')
    result=run.run_prepared(model,out,sim_timeout=10800,max_cycles=10**10)
    require(result['passed'] and result['cache_exact'] and result['architecture_audit']=='PASS'
            and result['bitwise_tensors']==result['total_tensors'] and result['performance']['accounting_closed'],case)
    hashes=read(out/'provenance.json')['sha256']
    actual={Path(k).name:v for k,v in hashes.items() if k.endswith('.so')}
    require(actual==meta['libraries'],'Library drift')
    if flags <= {'base','trace'}:
        for f in ('trace.csv','trace.csv.tasks.csv','trace.csv.admission.csv','performance.json'):
            require(digest(ref/f)==digest(out/f),f'Control drift: {f}')
    write(out/'complete.json',dict(case=case,cycles=result['performance']['ttft_cycles'],
          libraries=actual,plans={p.name:digest(p) for p in plan_files(out)},
          source=str(src),script=digest(Path(__file__))))
    print(case,result['performance']['ttft_cycles'],'cycles')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('cases',nargs='+')
    parser.add_argument('--base',type=Path,default=BASE)
    parser.add_argument('--jobs',type=int,default=4)
    parser.add_argument('--one',action='store_true')
    args=parser.parse_args()
    work=args.work.resolve()
    base=args.base.resolve()
    for sub in ('runs','logs'):
        (work/sub).mkdir(parents=True,exist_ok=True)
    if args.one:
        one(work,base,*args.cases)
    else:
        def start(case):
            name=case.replace(':','-')
            require('/' not in name and len(case.split(':'))==2,'Invalid case')
            if accepted(work/'runs'/name):
                return 0
            require(shutil.disk_usage(work).free>(20+args.jobs*9)*2**30,'Space')
            with (work/'logs'/(name+'.log')).open('x') as log:
                code=subprocess.call([sys.executable,str(Path(__file__).resolve()),str(work),case,
                                      '--base',str(base),'--one'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
            print(case,code,flush=True)
            return code
        with ThreadPoolExecutor(args.jobs) as pool:
            codes=list(pool.map(start,dict.fromkeys(args.cases)))
        sys.exit(any(codes))
