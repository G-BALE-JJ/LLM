"""Same-budget S1024 FFN study on the already verified v0.2 graph and DMA path."""
import argparse
from pathlib import Path
import os
from types import SimpleNamespace

from v02_l1 import WORK, read, write, freeze, contract, require, run_config, digest
from campaign import accepted
from graph import read_tasks, Storage
from ffn_planner import owner_stripes, profile, select
from dataflow_plan import plan
from cohort_analysis import audit_graph


def omissions(stripes, groups, policy):
    # Only remove eligibility. The original physical admission, transfer
    # and last-reader rules are checked on the resulting graph.
    require(policy in ('cap','b3','b4','b5','b6'),'Unknown planning policy')
    skip=set()
    owners=set()
    for g in groups:
        selections = {'cap':[[],[]],'b3':[[0,1],[0,1]]}.get(policy,g.get(policy))
        for w,indices in zip((g['leader'],g['peer']),selections,strict=True):
            require(w not in owners and len(set(indices))==(0 if policy=='cap' else 2)
                    and all(0<=j<16 for j in indices),'Unknown role or wrong budget')
            owners.add(w)
            stripe=stripes[w]
            require(len(stripe)==32 and all(r['bytes']==65536 and len(r['readers'])==4
                    for r in stripe),'Invalid FFN stripe')
            # First six pairs remain eligible. Omit 7/8 and redistribute
            # one pair's worth of capacity among 9..16.
            skip.update(r['task'] for j,r in enumerate(stripe) if j>=12 and j-16 not in indices)
    require(owners==set(stripes) and len(owners)==16,'Missing cohort')
    return skip


def prepare(work):
    run_config()
    ref=work/'runs/s1024-direct+page+dma'
    require(accepted(ref),'Missing matched control')
    src=work/'inputs/s1024+page'
    cfg=read(ref/'manifest.json')['config']
    contract(cfg,'s1024')
    require(cfg['persistent_weights']==2 and cfg['ltcm_unified_sram_admission'],'Wrong training profile')
    costs=profile(ref)
    choices=select(costs)
    stripes=owner_stripes(src)
    write(work/'planning.json',dict(training=ref.name,decision=choices,profile=costs,
          profile_log=digest(ref/'sst.log'),dependencies=digest(ref/'schedule.bin'),
          budget='12 prefix objects + 2 suffix candidates, 64 KiB each. cap is prefix-only.',
          primary='B6 minus B5 TTFT in cycles, fixed direct+page+dma, same schedule'))
    for policy in ('cap','b3','b4','b5','b6'):
        meta=read(src/'manifest.json')
        _,tasks=read_tasks(src/'program.bin')
        skip=omissions(stripes,choices,policy)
        obj=SimpleNamespace(config=meta['config'],tasks=tasks,workers=16,cache_records=meta['cache'],
                  checks=[(s['name'],SimpleNamespace(**s)) for s in meta['checks']],skip_residency=skip)
        dest=work/'inputs'/('s1024+page+'+policy)
        dest.mkdir()
        before=set(meta['dataflow']['resident_tasks'])
        meta['dataflow']=plan(obj,dest)
        meta['dataflow']['ffn_hbm']=sorted(skip)
        require(before-set(meta['dataflow']['resident_tasks'])==skip and
                set(meta['dataflow']['resident_tasks'])<=before,'Unexpected candidate changes')
        require(digest(src/'schedule.bin')==digest(dest/'schedule.bin'),'Dependency drift')
        for name in ('program.bin','golden.bin'):
            os.link(src/name,dest/name)
        write(dest/'manifest.json',meta)
        audit_graph(dest,tasks,Storage(meta['checks']),meta)
        freeze(dest)
        print(policy,len(skip),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work',type=Path,default=WORK)
    prepare(parser.parse_args().work.resolve())
