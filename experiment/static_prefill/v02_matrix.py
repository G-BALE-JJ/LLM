"""Fixed comparison matrix, including explicit unmodified cases and storage bounds."""
from pathlib import Path
from statistics import geometric_mean
from collections import Counter
import argparse
import os

from v02_l1 import WORK, SHAPES, REFERENCE, accepted, digest, plan_files, read, write, require
from v02_batch import launch
from audit import table, rows
from graph import Storage

POLICIES={
    'standard':'standard',
    'page':'standard+page',
    'static':'standard+static',
    'static_page':'standard+static+page',
    'seam':'standard+seam',
    'direct':'direct',
    'direct_page':'direct+page',
    'dma':'direct+dma',
    'page_dma':'direct+page+dma',
    'joint':'direct+static+page+dma',
    'joint_seam':'direct+static+page+dma+seam',
}
PAIRS=[
    ('layout_standard','standard','page'),
    ('static_standard','standard','static'),
    ('static_page_standard','page','static_page'),
    ('seam_standard','standard','seam'),
    ('layout_direct','direct','direct_page'),
    ('layout_dma','dma','page_dma'),
    ('dma_direct','direct','dma'),
    ('dma_page','direct_page','page_dma'),
    ('static_dma_page','page_dma','joint'),
    ('seam_joint','joint','joint_seam'),
    ('joint_control','direct','joint'),
    ('joint_seam_control','direct','joint_seam'),
]


def case_map(work):
    result={}
    for shape in SHAPES:
        m=read(work/'graphs'/shape/'manifest.json')
        pad=Storage(m['checks']).by_name['lm_head']['address']%4096
        result[shape]={k:shape+':'+(v if pad else v.replace('+page','')) for k,v in POLICIES.items()}
    return result


def cases(matrix):
    # Batch all original graphs first so later cases can reuse the verified
    # immutable initial files without touching the private mmap outputs.
    names=[matrix[s][k] for k in POLICIES for s in SHAPES]
    names.extend(['s1024:standard+gamma','s512:direct+shared','s1024:direct+shared'])
    names.extend('s1024:direct+page+dma+'+policy for policy in ('cap','b3','b4','b5','b6'))
    return list(dict.fromkeys(names))


def inventory(work):
    """Measure unique allocated blocks, excluding immutable links outside this campaign."""
    files=Counter()
    observed={}
    for p in work.rglob('*'):
        if not p.is_file() or p.is_symlink():
            continue
        st=p.stat()
        key=st.st_dev,st.st_ino
        files[key]+=1
        observed[key]=st
    return dict(unique_bytes=sum(s.st_blocks*512 for s in observed.values()),
                exclusive_bytes=sum(s.st_blocks*512 for key,s in observed.items() if files[key]==s.st_nlink),
                paths=sum(files.values()),inodes=len(observed))


def summarize(work, output):
    root=work/'final'
    matrix=case_map(work)
    expected=cases(matrix)
    runs={r['case']:r for r in rows(root/'summary.csv')}
    require(len(expected)==len(runs) and set(runs)=={c.replace(':','-') for c in expected},
            'Not the requested full matrix')
    sweep=[]
    comparisons=[]
    for shape,row in matrix.items():
        group={k:runs[v.replace(':','-')] for k,v in row.items()}
        original=group['standard']
        baseline=read(work/'graphs'/shape/'frozen.json')
        env=read(work/'runs'/original['case']/'schedule_env.json')
        for name,r in group.items():
            p=work/'runs'/r['case']
            require(r['token']==original['token'] and r['tensors']==original['tensors']
                    and r['launches']==original['launches'],'Different work or output')
            require(digest(p/'schedule.bin')==baseline['schedule.bin'],'Schedule drift')
            schedule=dict(env)
            if 'seam' in name:
                schedule['GOLEM_REUSE_WINDOW_OVERLAP_N']='1'
            require(read(p/'schedule_env.json')==schedule,'Unexpected scheduling difference')
        sweep.append(dict(shape=shape,aligned_already=int(row['standard']==row['page']),
                          **{k:int(r['ttft']) for k,r in group.items()}))
        for label,a,b in PAIRS:
            x,y=group[a],group[b]
            delta={k:int(y[k])-int(x[k]) for k in (
                'ttft','pre_lm','lm_span','post_lm','lm1_max_write','critical_output','critical_mac',
                'down_end','partner_gap','after_group','dma_pages','dma_busy','translation_backpressure',
                'hbm_read_bytes','hbm_write_bytes','noc_link_byte_hops','resident_consumer_bytes')}
            require(delta['ttft']==delta['pre_lm']+delta['lm_span']+delta['post_lm'],'TTFT delta')
            comparisons.append(dict(shape=shape,contrast=label,before=x['case'],after=y['case'],
                  applied=int(x['case']!=y['case']),ratio=int(y['ttft'])/int(x['ttft']),
                  **{'d_'+k:v for k,v in delta.items()}))
    effects=[]
    for label,a,b in PAIRS:
        subset=[v for v in comparisons if v['contrast']==label]
        effects.append(dict(contrast=label,before=a,after=b,active=sum(v['applied'] for v in subset),
                       wins=sum(v['d_ttft']<0 for v in subset),losses=sum(v['d_ttft']>0 for v in subset),
                       ratio=geometric_mean(v['ratio'] for v in subset)))
    stats={k:sum(int(r[k]) for r in runs.values()) for k in
           ('tensors','tasks','verified_tiles','down_c_claims','dma_pages','allocator_directory_denials',
            'allocator_capacity_denials','allocator_segment_denials')}
    output.mkdir(parents=True)
    for filename,data in [('sweep',sweep),('contrasts',comparisons),('effects',effects)]:
        table(output/(filename+'.csv'),data)
    write(output/'totals.json',dict(**stats,runs=len(runs),storage=inventory(work)))
    print(len(runs),stats)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['list','run','summary'])
    parser.add_argument('--work',type=Path,default=WORK)
    parser.add_argument('--reference',type=Path,default=REFERENCE)
    parser.add_argument('--jobs',type=int,default=3)
    args=parser.parse_args()
    work=args.work.resolve()
    names=cases(case_map(work))
    if args.action=='list':
        print('\n'.join(names))
    elif args.action=='run':
        # Plan generation reads the measured S1024 control. Finish that control
        # before launching the final five runs.
        from v02_plan import prepare
        if launch(work,args.reference.resolve(),names[:-5],args.jobs):
            raise SystemExit('Incomplete matrix')
        if not (work/'planning.json').exists():
            prepare(work)
        raise SystemExit(launch(work,args.reference.resolve(),names[-5:],args.jobs))
    else:
        summarize(work,work/'analysis')
