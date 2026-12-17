"""Move only the immutable LM weight in the existing four-node HBM address space.

The new logical image is sparse. It has a hole at the former weight address,
not two physical copies. There is no runtime copy, new decoder or remapping.
"""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
import argparse
import os
import shutil
import struct
import subprocess
import sys

from campaign import (ROOT, SHAPES, setup, run, read, write, digest, plan_files, accepted,
                      private_nodes, check_config)
from graph import require, read_tasks, Storage, Dependencies
from matched_l1 import BASE, MODE
from tu_l1 import Frozen, settings

PAGE = 4096
BLOCK = 4 << 20


def placement(manifest, old_size, aligned):
    cfg = manifest['config']
    check_config(cfg,layers=1)
    lm, = (s for s in manifest['checks'] if s['name']=='lm_head')
    old = lm['address']
    length = lm['rows']*lm['rs']
    require(lm['rows']==cfg['vocab'] and lm['cols']==cfg['hidden']
            and lm['rs']==2*cfg['hidden'] and 'lm_head' in cfg['packed_weight_tensors'],
            'Unexpected LM layout')
    # Keep the initial node index. The shift-only control and the page-aligned
    # layout occupy the same row range, differing by the offset inside a page.
    step = 64 << 20
    new = old + ((old_size-old+PAGE-1+step-1)//step)*step
    if aligned:
        new -= new % PAGE
    require(old+length <= old_size <= new and new+length <= 4*cfg['hbm_node_mib']*2**20,
            'Overlapping or oversized static weight placement')
    return dict(old=old,new=new,length=length,old_size=old_size,new_size=new+length,aligned=aligned)


def move_descriptors(tasks, mapping):
    before = mapping['old']
    cursor = before
    for t in sorted((t for t in tasks if t[31]),key=lambda t:t[5]):
        require(t[5]==cursor and t[38] and t[31]==5 and t[8]%64==0 and t[9]*2==t[13],
                'Not a complete packed LM partition')
        cursor += t[8]*t[13]
        t[5] += mapping['new']-before
    require(cursor==before+mapping['length'], 'Truncated LM weight')


def copy_ranges(original, target, mapping, header=None, tasks=None):
    before, after, size = (mapping[k] for k in ('old','new','length'))
    offset = 32 if header else 0
    with original.open('rb') as src, target.open('xb') as dst:
        if header:
            dst.write(struct.pack('<4Q',*header[:3],mapping['new_size']))
        for a,b,n in [(0,0,before),(before+size,before+size,mapping['old_size']-before-size),
                      (before,after,size)]:
            src.seek(offset+a)
            dst.seek(offset+b)
            while n:
                buf = src.read(min(BLOCK,n))
                require(buf,'Short original image')
                if buf.strip(b'\0'):
                    dst.write(buf)
                else:
                    dst.seek(len(buf),1)
                n -= len(buf)
        dst.truncate(offset+mapping['new_size'])
        if header:
            for t in tasks:
                dst.write(struct.pack('<40Q',*t))


def verify_bytes(old, new, mapping, offset=0):
    """Prove inverse relocation on all bytes, including padding and vacated pages."""
    a,b,n = (mapping[k] for k in ('old','new','length'))
    end = mapping['old_size']
    with old.open('rb') as left, new.open('rb') as right:
        for x,y,s in [(0,0,a), (a,b,n), (a+n,a+n,end-a-n), (None,a,n), (None,end,b-end)]:
            if x is not None:
                left.seek(offset+x)
            right.seek(offset+y)
            while s:
                step = min(BLOCK,s)
                block = right.read(step)
                require(len(block)==step and (not block.strip(b'\0') if x is None
                        else block==left.read(step)), 'Relocation modified unrelated data')
                s -= step
        if not offset:
            require(new.stat().st_size==mapping['new_size'], 'Relocated oracle length')


def prepare(work, base, shape, aligned):
    setup(work)
    src = base/'inputs'/shape
    source = Frozen(src,MODE)
    manifest = read(src/'manifest.json')
    header,tasks = read_tasks(src/'program.bin')
    mapping = placement(manifest,header[3],aligned)
    require(header[3]==len(source.initial) and mapping['old']%PAGE, 'Already page aligned')
    name = shape+('-page' if aligned else '-shift')
    dest = work/'graphs'/name
    dest.mkdir(parents=True)
    move_descriptors(tasks,mapping)
    next(s for s in manifest['checks'] if s['name']=='lm_head')['address']=mapping['new']
    graph = Dependencies(tasks,Storage(manifest['checks']),manifest['config']['workers'])
    graph.check_coverage(manifest['config'],{})
    graph.add_lanes()
    graph.check_schedule(src)
    graph.check_residency(src)
    copy_ranges(src/'program.bin',dest/'program.bin',mapping,header,tasks)
    copy_ranges(src/'golden.bin',dest/'golden.bin',mapping)
    for kind,n in [('program.bin',32),('golden.bin',0)]:
        verify_bytes(src/kind,dest/kind,mapping,n)
    require(read_tasks(dest/'program.bin')==((*header[:3],mapping['new_size']),tasks),
            'Relocated program mismatch')
    for f in plan_files(src):
        os.link(f,dest/f.name)
    write(dest/'manifest.json',manifest)
    write(dest/'placement.json',dict(mapping,shape=shape,source=str(src),source_hashes=source.hashes,
          inverse_input_exact=True,inverse_golden_exact=True,driver=digest(Path(__file__))))
    write(dest/'hashes.json',{p.name:digest(p) for p in [dest/'program.bin',dest/'golden.bin',
                                                      dest/'manifest.json',*plan_files(dest)]})
    print(name, 'verified', mapping,flush=True)


def execute(work,base,name,dma):
    setup(work)
    os.environ.update(settings(MODE))
    src = work/'graphs'/name
    record = read(src/'placement.json')
    shape = record['shape']
    frozen = Frozen(src,MODE)
    require(record['source_hashes']==read(base/'inputs'/shape/'hashes.json') and
            record['driver']==digest(Path(__file__)), 'Source drift')
    ref = base/'runs'/(shape+'-'+MODE)
    prov = read(ref/'provenance.json')
    libs = [Path(p) for p in prov['library_paths']]
    for k,h in prov['sha256'].items():
        if k.endswith(('.so','.cc','.cpp','.h','.sv','.yaml','.py')):
            require(digest(ROOT/k)==h, 'Build drift '+k)
    run.build = lambda:libs[0]
    run.network_libraries = lambda:libs[1:]
    mode = 'dma' if dma else 'base'
    if dma:
        frozen.config['persistent_weights'] = 2
        run.prepare_hbm = partial(private_nodes,init_control=work/'runs'/(name+'-base'))
    output = work/'runs'/(name+'-'+mode)
    result = run.run_prepared(frozen,output,sim_timeout=10800,max_cycles=10**10)
    require(result['passed'] and result['cache_exact'] and result['architecture_audit']=='PASS'
            and result['bitwise_tensors']==result['total_tensors'] and result['performance']['accounting_closed'],
            'Invalid relocation result')
    libs = {Path(k).name:v for k,v in read(output/'provenance.json')['sha256'].items() if k.endswith('.so')}
    require(libs==read(ref/'complete.json')['libraries'] and
            read(output/'resolved_network.json')==read(ref/'resolved_network.json') and
            read(output/'schedule_env.json')==read(ref/'schedule_env.json'), 'Changed hardware or schedule')
    write(output/'complete.json',dict(case=name+':'+mode,cycles=result['performance']['ttft_cycles'],
          inputs=frozen.hashes,plans={p.name:digest(p) for p in plan_files(output)},libraries=libs,
          script=digest(Path(__file__))))
    print(output.name,result['performance']['ttft_cycles'],'cycles',flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('--base', type=Path,default=BASE)
    parser.add_argument('--jobs', type=int,default=2)
    parser.add_argument('--one',nargs=2,help=argparse.SUPPRESS)
    parser.add_argument('--shapes',nargs='+',choices=SHAPES,default=list(SHAPES))
    args = parser.parse_args()
    w,base = args.work.resolve(),args.base.resolve()
    for sub in ('graphs','logs','runs'):
        (w/sub).mkdir(exist_ok=True,parents=True)
    if args.one:
        name,action = args.one
        if action=='prepare':
            prepare(w,base,name.rsplit('-',1)[0],name.endswith('-page'))
        else:
            execute(w,base,name,action=='dma')
        return
    jobs = []
    for shape in args.shapes:
        m = read(base/'inputs'/shape/'manifest.json')
        if Storage(m['checks']).by_name['lm_head']['address'] % PAGE:
            jobs.append(shape+'-page')
            if shape=='s1024':
                jobs.append(shape+'-shift')
        else:
            print(shape,'already aligned')
    def series(name):
        for action in ('prepare','base','dma'):
            out = w/'runs'/(name+'-'+action)
            done = (w/'graphs'/name/'hashes.json').is_file() if action=='prepare' else accepted(out)
            if done:
                continue
            require(shutil.disk_usage(w).free > (24+args.jobs*12)*2**30, 'Insufficient headroom')
            with (w/'logs'/(name+'-'+action+'.log')).open('x') as stream:
                print(name,action,flush=True)
                ret = subprocess.call([sys.executable,str(Path(__file__).resolve()),str(w),
                                      '--base',str(base),'--one',name,action],cwd=ROOT,
                                      stdout=stream,stderr=subprocess.STDOUT)
                if ret:
                    return ret
        return 0
    with ThreadPoolExecutor(args.jobs) as pool:
        codes = list(pool.map(series,dict.fromkeys(jobs)))
    raise SystemExit(any(codes))


if __name__=='__main__':
    main()
