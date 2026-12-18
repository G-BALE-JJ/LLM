"""Audit single-layer scheduling pairs and reconstruct native tile intervals."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import re

from audit import analyze, rows, table, role
from campaign import accepted, read, write, digest, SHAPES
from graph import Storage, read_tasks, require
from tu_l1 import settings
from metrics import projection_trace_mode, tu_timing, validate_tu_interval

MAC = re.compile(rb'core=(\d+).*?start_tick=(\d+) done_tick=(\d+).*?client=(\d+)')
EVENT = re.compile(rb'resource=(\w+) core=(\d+) request=(\d+) tag=(\d+).*?submit_tick=(\d+) start_tick=(\d+) done_tick=(\d+) visible_tick=(\d+).*?client=(-?\d+)')
FFN = ('gate', 'up', 'down')


def records(path):
    manifest = read(path/'manifest.json')
    storage = Storage(manifest['checks'])
    _, tasks = read_tasks(path/'program.bin')
    order = defaultdict(list)
    for r in rows(path/'trace.csv.tasks.csv'):
        i = int(r['task'])
        t = tasks[i]
        if t[3] != 1 or t[31]:
            continue
        order[t[1]].append((int(r['worker_start_cycle']), int(r['worker_end_cycle']),
                            i, role(t,storage).split('.')[-1], t))
    return {w:sorted(v) for w,v in order.items()}


def intervals(path):
    mode = read(path/'complete.json')['case'].split(':')[1]
    cfg = read(path/'manifest.json')['config']
    tpc = read(path/'performance.json')['ticks_per_cycle']
    opts = read(path/'schedule_env.json') if (path/'schedule_env.json').exists() else settings(mode)
    wave = int(opts['GOLEM_REUSE_WINDOW_SCATTER_WAVE'])
    ng = int(opts.get('GOLEM_REUSE_WINDOW_ARRAY_GROUPS', '2'))
    events = defaultdict(list)
    flows = {}
    with (path/'sst.log').open('rb') as stream:
        for line in stream:
            if line.startswith(b'[RESOURCE_INTERVAL] domain=array resource=compute '):
                w,a,b,n = map(int,MAC.search(line).groups())
                fields = dict(re.findall(r'(\w+)=([^\s]+)',line.decode()))
                _, _, _, duration = validate_tu_interval(fields,cfg,tpc)
                require(a%tpc==0 and b-a==duration*tpc,'MAC duration')
                events[w].append((a//tpc,n,duration))
            elif line.startswith(b'[GEMM_WINDOW_FLOW]'):
                d = {k.decode():int(v) for k,v in re.findall(rb'(\w+)=(\d+)',line)}
                flows[d['epoch']] = d
            elif line.startswith((b'[GEMM_WINDOW_BRIDGE]',b'[GEMM_A_PIPELINE]')):
                require(b'live_at_finish=0' in line,'Live operands at finish')
    gaps = defaultdict(Counter)
    totals = defaultdict(Counter)
    for w, jobs in records(path).items():
        ev = sorted(events[w])
        k = 0
        for a,b,i,name,t in jobs:
            count = ((t[8]+63)//64)*((t[9]+63)//64)
            groups = ng if t[7]>32 else 1
            sizes = [t[7]] if groups==1 else [32,t[7]-32]
            flow = flows.pop(i)
            require(flow['groups']==groups, 'Group configuration mismatch')
            mac = ev[k:k+count*groups]
            k += len(mac)
            require(len(mac)==count*groups and a<=mac[0][0] and mac[-1][0]+mac[-1][2]<=b and
                    [n for _,n,_ in mac]==sizes*count, f'Unmatched compute {path} {i}')
            c = totals[name]
            c.update({k:flow[k] for k in ('wait_b_dma','wait_b_gm','wait_a','wait_output',
                                         'phase_restore','phase_drain','output_compute_overlap')})
            c.update(tasks=1, tiles=count, busy_tu_cycles=sum(n*d for _,n,d in mac), service=b-a)
            if name not in FFN or t[7]!=64:
                continue
            for j in range(1,count):
                start = mac[j*groups][0]
                prev = mac[(j-1)*groups][0]
                gap = start-mac[j*groups-1][0]-mac[j*groups-1][2]
                # For split groups group 0 may start before group 1 is done.
                require(all(mac[j*groups+x][0]>=mac[(j-1)*groups+x][0]+mac[(j-1)*groups+x][2]
                            for x in range(groups)) and (not wave or gap>=0),'Illegal same-bank overlap')
                stride = min(32,(t[9]+63)//64)
                window = 'within'
                if not j%stride:
                    window = 'tile'
                    width = (t[8]+63)//64 if name=='down' and t[8]==2048 and t[9]==8192 else 4
                    if j%(stride*width)==0:
                        window='window'
                gaps[name,window,'idle'][max(0,gap)] += 1
                gaps[name,window,'period'][start-prev] += 1
                gaps[name,window,'overlap'][max(0,-gap)] += 1
    require(not flows, 'Unmatched flow diagnostics')
    result = []
    for (name,kind,metric), hist in sorted(gaps.items()):
        n = sum(hist.values())
        total = sum(t*v for t,v in hist.items())
        mode, freq = hist.most_common(1)[0]
        result.append(dict(case=path.name,op=name,kind=kind,metric=metric,count=n,
            minimum=min(hist),maximum=max(hist),mean=round(total/n,4),total=total,mode=mode,frequency=freq))
    return result,[dict(case=path.name,op=k,**v) for k,v in totals.items()]


def detail(path):
    """Match TE issue, array services and native MAC by local request and cycle."""
    jobs = records(path)
    cfg=read(path/'manifest.json')['config'] if (path/'manifest.json').exists() else {}
    _, duration = tu_timing(projection_trace_mode(cfg),64)
    mode = path.name.split('-')[-1].split('+')[0]
    if (path/'schedule_env.json').exists():
        env=read(path/'schedule_env.json')
        mode='wave' if env.get('GOLEM_REUSE_WINDOW_SCATTER_WAVE')=='1' else (
              'single' if env.get('GOLEM_REUSE_WINDOW_ARRAY_GROUPS')=='1' else 'split')
    groups = 1 if mode=='single' else 2
    cursors = Counter()
    counts = Counter()
    samples = {}
    state = defaultdict(dict)
    with (path/'sst.log').open('rb') as stream:
        for line in stream:
            if not line.startswith(b'[RESOURCE_INTERVAL]'):
                continue
            resource, *raw = EVENT.search(line).groups()
            w,request,tag,sub,start,end,visible,client = map(int,raw)
            sub,start,end,visible = [x//1000 for x in (sub,start,end,visible)]
            if w not in jobs:
                continue
            j = cursors[w]
            while j<len(jobs[w]) and jobs[w][j][1]<=start:
                j+=1
            if j!=cursors[w]:
                state[w].clear()
                cursors[w]=j
            if j==len(jobs[w]):
                continue
            a,b,i,name,t=jobs[w][j]
            if name not in FFN or start<a or t[7]!=64:
                continue
            s=state[w]
            if resource==b'command_queue':
                if client==1:
                    s['B']=(sub,start,tag)
                elif client==3:
                    s['A']=(sub,start,tag)
                elif client==9:
                    group=s.get('launches',0)%groups
                    s['launches']=s.get('launches',0)+1
                    if 'B' in s:
                        bs,bi,bt=s.pop('B')
                        ax,ai,at=s.pop('A')
                        b0,b1,btag=s.pop('matrix_broadcast')
                        a0,a1,atag=s.pop('input_scatter')
                        require((bt,at)==(btag,atag) and bi<=b0 and ai<=a0,'Mismatched programs')
                        # In split mode, programming group 0 can overlap the
                        # other group's MAC. Check against its own ACK only.
                        predecessor=groups-1 if mode=='wave' else group
                        if ('done',predecessor) in s:
                            done,ack=s['done',predecessor]
                            parts=(ack-done,bs-ack,bi-bs,b0-bi,b1-b0,ax-b1,ai-ax,a0-ai,a1-a0,sub-a1,start-sub)
                            require(min(parts)>=0 and sum(parts)==start-done,'Unsafe programming')
                            key=(name,group,start-done,parts)
                            counts[key]+=1
                            samples.setdefault(key,(i,w,done,start))
                    s[request]=(start,group)
                    s.pop('A',None)
            elif resource in (b'matrix_broadcast',b'input_scatter'):
                s[resource.decode()]=(start,end,tag)
            elif resource==b'array_compute':
                launch,group=s.pop(request)
                require(launch==start and end-start==duration,'Invalid launch')
                s['done',group]=(end,visible)
    keys='completion before_B B_issue B_queue B_service to_A A_issue A_queue A_service to_launch launch_issue'.split()
    result=[]
    for key,n in counts.most_common():
        name,group,gap,parts=key
        i,w,done,start=samples[key]
        result.append(dict(case=path.name,op=name,group=group,gap=gap,count=n,task=i,worker=w,done=done,start=start,
                           **dict(zip(keys,parts,strict=True))))
    return result


def process(path):
    data = analyze(path,l1=True)
    data['gaps'],data['flow']=intervals(path)
    if path.name.endswith('+detail'):
        data['commands']=detail(path)
        expected=sum(r['count'] for r in data['gaps'] if r['metric']=='idle')
        if 'split' in path.name:
            expected *= 2
        require(sum(r['count'] for r in data['commands'])==expected,'Incomplete command decomposition')
    return data


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--jobs',type=int,default=3)
    args=parser.parse_args()
    work=args.work.resolve()
    paths=sorted(p.parent for p in (work/'runs').glob('*/complete.json'))
    require(paths,'No completed runs')
    pending = [p.name for p in (work/'runs').iterdir() if not accepted(p)]
    require(not pending, f'Incomplete runs: {pending}')
    verified = set()
    result=defaultdict(list)
    libs=None
    for p in paths:
        shape,mode=read(p/'complete.json')['case'].split(':')
        meta=read(p/'complete.json')
        require(accepted(p) and shape in SHAPES,'Incomplete run')
        env=read(p/'schedule_env.json')
        require(all(env[k]==v for k,v in settings(mode).items()),'Launch environment')
        require(meta['inputs']==read(work/'inputs'/shape/'hashes.json'),'Input mismatch')
        for name, expected in meta['inputs'].items():
            frozen=work/'inputs'/shape/name
            if frozen not in verified:
                require(digest(frozen)==expected, f'Frozen input changed: {frozen}')
                verified.add(frozen)
            if name != 'manifest.json':
                require((p/name).samefile(frozen) or digest(p/name)==expected, f'Input changed: {p/name}')
        # The initial S17 smoke test predates the window change. Its rebuilt
        # control must match all timing evidence before it can replace it.
        if p.name=='s17-wave' and accepted(work/'runs/s17-wave+repeat'):
            # This row is retained as evidence, excluded from paired results.
            # The comparison uses wave+repeat on the current build.
            continue
        if libs is None:
            libs=meta['libraries']
        require(libs==meta['libraries'],'Library drift')
    args.out.mkdir(parents=True)
    for shape in {read(p/'complete.json')['case'].split(':')[0] for p in paths}:
        require(accepted(work/'runs'/(shape+'-wave')), f'Missing control: {shape}')
    with ProcessPoolExecutor(args.jobs) as pool:
        for p,data in zip(paths,pool.map(process,paths),strict=True):
            row=data['summary'][0]
            row['layers']=1
            row['comparison']=('smoke' if p.name=='s17-wave' and accepted(work/'runs/s17-wave+repeat')
                               else 'paired')
            row['hybrid_sha256']=read(p/'complete.json')['libraries']['libhybrid.so']
            for name,items in data.items():
                result[name].extend(items)
            print(p.name,data['summary'][0]['ttft'],flush=True)
    for p in paths:
        if p.name.endswith(('+repeat','+detail')):
            baseline=p.with_name(p.name.rsplit('+',1)[0])
            for f in ('trace.csv','trace.csv.tasks.csv','trace.csv.admission.csv','performance.json'):
                require(digest(p/f)==digest(baseline/f),f'Control mismatch {p} {f}')
    matrix=[]
    paired={(r['shape'],r['policy']):r for r in result['summary'] if r['comparison']=='paired'}
    for shape in SHAPES:
        if not any(key[0]==shape for key in paired):
            continue
        base='wave+repeat' if shape=='s17' and (shape,'wave+repeat') in paired else 'wave'
        modes=(base,'single','split','wave+seam','single+seam','split+seam')
        if all((shape,m) in paired for m in modes):
            values={m.split('+repeat')[0]:paired[shape,m]['ttft'] for m in modes}
            matrix.append(dict(shape=shape,**values,
                               gain_pct=round(100*(1-values['split+seam']/values['wave']),3)))
    table(args.out/'comparison.csv',matrix)
    for name,items in result.items():
        table(args.out/(name+'.csv'),items)
    write(args.out/'libraries.json',libs)


if __name__=='__main__':
    main()
