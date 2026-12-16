"""Direct-manager FFN campaign. Keep the complete node images for every case."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

from benchmark import configure, run_config, run_prepared, SHAPES, ROOT
import build

OUT = ROOT/'experiment/results/ffn_pressure_20261216'


def groups(path):
    with path.open('rb') as f:
        def word():
            return struct.unpack('<Q',f.read(8))[0]
        assert word()==1
        for _ in range(word()):
            yield word(),word(),[word() for _ in range(word())]
        assert not f.read()


def limit_backlog(path, keep_pairs=7):
    # Limit residency to the first window + three pairs of blocked output.
    # Apply only to same-worker 64x8192 Down with a 32-tile A window.
    with (path/'ltcm_peer_activations.bin').open('rb') as f:
        def word():
            return struct.unpack('<Q',f.read(8))[0]
        assert word()==2
        later=set()
        for _ in range(word()):
            readers=[word() for _ in range(word())]
            users=[word() for _ in range(word())]
            if len(readers)==1:
                assert len(users)==64
                later.update(users[4*keep_pairs:])
    if not later:
        return
    pairs=list(groups(path/'ltcm_ffn_groups.bin'))
    omit=set()
    for a,b,users in pairs:
        if later.intersection(users):
            assert len(users)==4 and later.issuperset(users)
            omit.update((a,b))
    assert len(omit)*2==len(later)
    # Replace only the new run's links via fresh files, preserving the source.
    def replace(name,data):
        tmp=path/(name+'.new')
        tmp.write_bytes(data)
        os.replace(tmp,path/name)
    def pack(*words):
        return struct.pack(f'<{len(words)}Q',*words)
    remaining=[pack(a,b,len(u),*u) for a,b,u in pairs if a not in omit]
    replace('ltcm_ffn_groups.bin',pack(1,len(remaining))+b''.join(remaining))
    records=[]
    consumers=[]
    with (path/'residency.bin').open('rb') as r,(path/'ltcm_objects.bin').open('rb') as o:
        count,=struct.unpack('<Q',r.read(8))
        assert o.read(16)==pack(1,count)
        for _ in range(count):
            rec=r.read(72)
            n,=struct.unpack('<Q',o.read(8))
            ids=o.read(n*8)
            if struct.unpack_from('<Q',rec)[0] not in omit:
                records.append(rec)
                consumers.append(pack(n)+ids)
        assert not r.read() and not o.read() and count-len(records)==len(omit)
    replace('residency.bin',pack(len(records))+b''.join(records))
    replace('ltcm_objects.bin',pack(1,len(records))+b''.join(consumers))
    manifest=json.loads((path/'manifest.json').read_text())
    plan=manifest['dataflow']
    plan.update(resident_outputs=len(records),ltcm_ffn_groups=len(remaining),
                resident_tasks=sorted(set(plan['resident_tasks'])-omit),ffn_hbm=sorted(omit))
    (path/'manifest.json').write_text(json.dumps(manifest)+'\n')


def one(shape,mode):
    run_config()
    build.BUILD=OUT/'build'
    model=configure(shape,'base')
    model.config.update(observe_dma_pages=True,ltcm_protect_dma_window=mode in ('window','both'))
    if mode in ('cap','both'):
        save=model.save
        def compile_plan(path):
            image=save(path)
            limit_backlog(path)
            return image
        model.save=compile_plan
    result=run_prepared(model,OUT/f'{shape}-{mode}',sim_timeout=10800,max_cycles=10000000000)
    print(result['passed'],result['architecture_audit'],result['performance']['ttft_cycles'])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--one',nargs=2)
    parser.add_argument('--jobs',type=int,default=6)
    args=parser.parse_args()
    if args.one:
        one(*args.one)
    else:
        OUT.mkdir(parents=True,exist_ok=True)
        def launch(pair):
            name='-'.join(pair)
            if (OUT/name/'host_timing.json').exists():
                return 0
            with (OUT/(name+'.log')).open('x') as log:
                code=subprocess.call([sys.executable,__file__,'--one',*pair],stdout=log,stderr=subprocess.STDOUT)
            print(name,code,flush=True)
            return code
        # No single-reader window means both cap arms are identical to their controls.
        cases=[(s,m) for s in ('s1024','s512','s256','s65','s65-h1024','s64','s17')
               for m in (('base','window','cap','both') if s=='s1024' else ('base','window'))]
        with ThreadPoolExecutor(args.jobs) as pool:
            codes=list(pool.map(launch,cases))
        sys.exit(any(codes))
