"""Independent campaign audit of frozen sources, timing, and mode coverage."""
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re

from benchmark import DEFAULT, SHAPES, ROOT, GEOMETRY, prepared, configure
from report import rows, load, write

REQUIRED=('base','full')
SCREENING=REQUIRED+('weights','lean','joint')


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def audit(w, require_complete=True, screening=False):
    evidence=[]
    refs={}
    shape_hashes={}
    cached={}
    baseline={'s17':1342548,'s64':1670977,'s65':2559725,'s256':3185728,
              's512':4823057,'s1024':9926012,'s65-h1024':1365255}
    cases=list(rows(w/'summary.csv'))
    if require_complete:
        expected={s+'-'+p for s in SHAPES for p in (SCREENING if screening else REQUIRED)}
        missing=expected-{c['case'] for c in cases}
        if missing:
            raise ValueError(f'Missing matched runs {sorted(missing)}')
    for c in cases:
        run=w/'runs'/c['case']
        shape,mode=c['shape'],c['policy']
        cfg=load(run/'manifest.json')['config']
        expected=configure(shape,mode).config
        for key in set(k for k in expected if k.startswith(('ltcm_', 'persistent_'))) | set(
                   k for k in cfg if k.startswith(('ltcm_','persistent_'))):
            assert expected.get(key)==cfg.get(key),(run,key)
        assert (cfg['ltcm_page_bytes'],cfg['ltcm_directory_entries'],cfg['ltcm_segments'])==(4096,72,4)
        assert cfg['ltcm_rtl_timing'] and cfg['ltcm_rtl_direct'] and not cfg.get('ltcm_rtl_stream')
        assert cfg['ltcm']['gm_sram']['bytes']==2097152 and cfg['ltcm']['gm_sram']['bytes_per_cycle']==256
        assert cfg['ltcm']['gm_sram']['read_ports']==cfg['ltcm']['gm_sram']['write_ports']==1
        if mode=='base':
            assert int(c['ttft_cycles'])==baseline[shape],(shape,c['ttft_cycles'],baseline[shape])
        ref=prepared(GEOMETRY,shape)
        for file in ['program.bin','schedule.bin','golden.bin','residency.bin']:
            assert (ref/file).samefile(run/file)
        hashes=load(run/'provenance.json')['sha256']
        for path,d in hashes.items():
            if path.endswith('/program.bin'):
                assert d==shape_hashes.setdefault(shape,d)
                continue
            assert d==refs.setdefault(path,d),path
            if path not in cached:
                cached[path]=digest(ROOT/path)
            assert d==cached[path],path
        if not cfg.get('persistent_q_tiles'): assert int(c['queries'])==0
        if not cfg.get('persistent_context'): assert int(c['resumed'])==0
        if not cfg.get('persistent_landing'): assert int(c['carried'])==0
        if not cfg.get('persistent_finish_first'): assert int(c['reordered'])==0
        if not cfg.get('persistent_weights'): assert int(c['mapped_tiles'])==0
        assert int(c['mapped_tiles'])==int(c['mapped_acks']) and int(c['mapped_bytes'])==8192*int(c['mapped_acks'])
        assert int(c['peak'])<=24
        assert int(c['peak_entries'])<=72 and float(c['peak_page_percent'])<=100
        if shape=='s1024':
            assert int(c['down_c_claims'])==32
            for name,field in [('q_tiles','queries'),('attention','scratch'),('context','resumed'),
                               ('weights','mapped_tiles'),('ffn','ffn_rebind'),('landing','carried')]:
                if cfg.get('persistent_'+name):
                    assert int(c[field])>0,(run,field)
        totals=Counter()
        with (run/'sst.log').open() as f:
            for line in f:
                if not line.startswith(('[HYBRID_WEIGHT_SHARE]','GOLEM_LOCAL_GM_STATS ')): continue
                values={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',line)}
                if values.get('core',16)>=16: continue
                if line.startswith('[HYBRID_WEIGHT_SHARE]'):
                    assert values['released']==1 and values['slots']==4
                    if values['shared_b']:
                        assert values['core']==values['leader'] and not values['gm_write']
                        totals['leader_epochs']+=1
                        totals['local_copy_avoided_bytes']+=values['requests']*8192
                else:
                    for k in ['gmem_local_read_bytes','gmem_local_write_bytes',
                              'gmem_local_queue_rejected','gmem_dma_landing_backpressure_retries']:
                        totals[k]+=values[k]
        if not cfg.get('persistent_leader'): assert not totals['leader_epochs']
        if cfg.get('persistent_leader') and shape=='s1024':assert totals['leader_epochs']>0
        assert totals['gmem_local_write_bytes']>=int(c['mapped_bytes'])
        evidence.append(dict(case=c['case'],leader_epochs=totals['leader_epochs'],
                             local_copy_avoided_bytes=totals['local_copy_avoided_bytes'],
                             **{k:v for k,v in totals.items() if k.startswith('gmem_')}))
    write(w/'resources.csv',evidence)
    print(f'PASS {len(cases)} graphs, {len(shape_hashes)} programs, {len(refs)} common inputs,',
          sum(int(c['tensors']) for c in cases),'bitwise tensors')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--workspace',type=Path,default=DEFAULT)
    ap.add_argument('--screening',action='store_true')
    ap.add_argument('--partial',action='store_true')
    args=ap.parse_args()
    audit(args.workspace.resolve(),not args.partial,args.screening)
