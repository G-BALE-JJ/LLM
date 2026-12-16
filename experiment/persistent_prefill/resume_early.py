"""Repeat interrupted real runs using their immutable inputs and original libraries."""
import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from early_window import OUT
from inputs import ROOT, run_config
import run

MODES=('late9','nineweight','prevweight','weight','packedbase','packedprevious','packednineweight')


class Frozen:
    def __init__(self, source):
        self.source=source
        self.config=json.loads((source/'manifest.json').read_text())['config']
        with (source/'program.bin').open('rb') as f:
            self.initial=range(struct.unpack('<4Q',f.read(32))[3])

    def save(self,path):
        path.mkdir()
        for f in self.source.glob('*.bin'):
            if f.name.startswith(('ltcm_', 'hbm_init_node')) or f.name in (
                    'program.bin','golden.bin','schedule.bin','residency.bin'):
                os.link(f,path/f.name)
        (path/'manifest.json').write_bytes((self.source/'manifest.json').read_bytes())
        return path/'program.bin'


def repeat(mode):
    run_config()
    source=OUT/f's1024-{mode}'
    target=OUT/'replay'/source.name
    provenance=json.loads((source/'provenance.json').read_text())
    libs=list(map(Path,provenance['library_paths']))
    for key,digest in provenance['sha256'].items():
        if hashlib.sha256((ROOT/key).read_bytes()).hexdigest()!=digest:
            raise RuntimeError(key)
    def verify_init(path,size,node_bytes):
        with (path/'program.bin').open('rb') as image:
            image.seek(32)
            nodes=[(path/f'hbm_init_node{i}.bin').open('rb') for i in range(4)]
            try:
                for offset in range(0,size,4096):
                    count=min(4096,size-offset)
                    if nodes[(offset//4096)%4].read(count)!=image.read(count):
                        raise RuntimeError('HBM initialization mismatch')
            finally:
                for f in nodes:
                    f.close()
    run.build=lambda:libs[0]
    run.network_libraries=lambda:libs[1:]
    run.prepare_hbm=verify_init
    result=run.run_prepared(Frozen(source),target,sim_timeout=10800,max_cycles=10000000000)
    print(result['passed'],result['architecture_audit'],result['performance']['ttft_cycles'])


def start(mode):
    with (OUT/'replay'/f'{mode}.log').open('x') as log:
        return subprocess.call([sys.executable,__file__,mode],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)


if __name__=='__main__':
    if len(sys.argv)>1:
        repeat(sys.argv[1])
    else:
        (OUT/'replay').mkdir(exist_ok=True)
        with ThreadPoolExecutor(7) as pool:
            results=list(pool.map(start,MODES))
        print(results)
        sys.exit(any(results))
