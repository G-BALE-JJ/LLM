"""Compare FFN page pressure, useful occupancy, full graph and producer lifetimes."""
import csv
import json
from statistics import median

from ffn_pressure import OUT, SHAPES, groups
from pressure_report import audit, rows
from report import interval_bounds, stage_residency, operator_milestones, write


def measure(path, libraries, lifetimes, stages, root=None):
    name=path.name
    shape,mode=name.rsplit('-',1)
    control=(root or path.parent)/(shape+'-base')
    load=lambda filename: json.loads((path/filename).read_text())
    data=audit(path)
    assert len(list(path.glob('hbm_*_node*.bin')))==8
    if mode.startswith('packed'):
        assert (path/'schedule.bin').read_bytes()==(control/'schedule.bin').read_bytes()
    else:
        for filename in ('program.bin','golden.bin','schedule.bin'):
            assert (path/filename).samefile(control/filename)
    for key,value in load('provenance.json')['sha256'].items():
        if key.endswith(('.so','.cc','.h','.sv','.yaml')):
            assert libraries.setdefault(key,value)==value
    perf=load('performance.json')
    assert perf['accounting_closed']
    assert data['claims']==(32 if shape=='s1024' else 0)
    times={int(r['task']):r for r in rows(path/'trace.csv.tasks.csv')}
    writes={int(r['task']) for r in rows(path/'trace.csv.hbm_writes.csv')}
    holds=[]
    spilled=0
    for a,b,readers in groups(control/'ltcm_ffn_groups.bin'):
        ready=max(int(times[i]['retire_cycle']) for i in (a,b))
        first=min(int(times[i]['dispatch_cycle']) for i in readers)
        end=max(int(times[i]['retire_cycle']) for i in readers)
        assert ready<=first<=end
        holds.append(end-ready)
        count=sum(i in writes for i in (a,b))
        spilled+=count
        lifetimes.append(dict(run=name,worker=times[a]['worker'],gate=a,up=b,
                              first_reader=min(readers),ready=ready,dispatch=first,
                              last_ack=end,hold=end-ready,spilled=count))
    alloc=list(rows(path/'trace.csv.ltcm.csv'))
    dma=list(rows(path/'trace.csv.ltcm.csv.dma.csv'))
    bounds=interval_bounds(operator_milestones(path,load('manifest.json')),data['ttft'])
    usage=stage_residency(path,bounds)
    for label,start,end in bounds:
        stages.append(dict(run=name,stage=label,cycles=end-start,**usage[label]))
    data.update(tensors=load('validation.json')['bitwise_tensors'],
                gate_up_hbm_tasks=spilled,median_hold=median(holds) if holds else None,
                max_hold=max(holds,default=0),ffn_cycles=sum(b-a for k,a,b in bounds if 'FFN' in k),
                published_pct=round(sum((b-a)*usage[k]['published_residency_percent']
                                        for k,a,b in bounds)/data['ttft'],3),
                borrowed_byte_cycles=sum(int(r['borrowed_byte_cycles']) for r in alloc),
                dma_busy=sum(int(r['busy_cycles']) for r in dma),
                tu_pct=round(load('tu_utilization.json')['phases']['prefill']['compute_utilization_percent'],3),
                queue=sum(max(0,int(r['dispatch_cycle'])-max(1,int(r['ready_cycle']))) for r in times.values()),
                **{k:perf['prefill'][k] for k in ('hbm_read_bytes','hbm_write_bytes','worker_service_sum_cycles')})
    return data


if __name__=='__main__':
    libraries={}
    life=[]
    stages=[]
    summary=[measure(f.parent,libraries,life,stages) for f in sorted(OUT.glob('s*/host_timing.json'))]
    write(OUT/'lifetimes.csv',life)
    write(OUT/'stages.csv',stages)
    write(OUT/'summary.csv',summary)
    print(len(summary),'graphs',sum(r['tensors'] for r in summary),'bitwise tensors')
    for d in summary:
        print(*(d[k] for k in ('run','ttft','dma_pages','capacity_misses','gate_up_hbm_tasks','published_pct')))
