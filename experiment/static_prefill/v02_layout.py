"""Compact static LM placement without changing graph order or computed addresses."""
import argparse
from copy import deepcopy
import os
from pathlib import Path
import struct

from v02_l1 import WORK, SHAPES, contract, reserve_space, freeze, read, write, plan_files
from graph import Storage, Dependencies, read_tasks, require
from lm_placement import move_descriptors


def relocate(meta, tasks, size, align=True):
    st = Storage(meta['checks'])
    lm, gamma = st.by_name['lm_head'], st.by_name['final.gamma']
    old = lm['address']
    pad = old % 4096
    a = gamma['address']
    span = lm['rs']*lm['rows']
    require(0 < pad <= gamma['rs'] and gamma['rows']==1 and a+gamma['rs']==old
            and old+span<=size and lm['cols']==meta['config']['hidden'], 'Unexpected LM layout')
    # Keep gamma page index modulo 4 and offset identical. No other data moves.
    b = size + (a-size) % 16384
    new = old-pad if align else old
    mapping = dict(old=old,new=new,length=span,gamma_old=a,gamma_new=b,old_size=size,
                   new_size=b+gamma['rs'],gamma_bytes=gamma['rs'],aligned=align)
    require(mapping['new_size'] <= 4*meta['config']['hbm_node_mib']*2**20,'HBM overflow')
    move_descriptors(tasks,mapping)
    count=0
    for t in tasks:
        if t[5]==a and t[3]==2:
            require(st.name(t[6])=='prefill.finalnorm' and t[16]==2,'Unrecognized gamma consumer')
            t[5]=b
            count+=t[7]
    require(count==meta['config']['prompt'],'Incomplete final norm')
    gamma['address'],lm['address']=b,new
    meta['checks'].sort(key=lambda s:s['address'])
    return mapping


def image(source, dest, m, header=None, jobs=None):
    offset = 32 if header else 0
    a,b = m['gamma_old'],m['gamma_new']
    lm,n = m['old'],m['length']
    runs = [(0,0,a), (lm,m['new'],n), (lm+n,lm+n,m['old_size']-lm-n),
            (a,b,m['gamma_bytes'])]
    with source.open('rb') as src, dest.open('xb') as dst:
        if header:
            dst.write(struct.pack('<4Q',*header[:3],m['new_size']))
        for x,y,length in runs:
            src.seek(offset+x)
            dst.seek(offset+y)
            for pos in range(0,length,1<<20):
                chunk=src.read(min(1<<20,length-pos))
                require(len(chunk)==min(1<<20,length-pos),'Truncated source')
                if chunk.strip(b'\0'):
                    dst.write(chunk)
                else:
                    dst.seek(len(chunk),1)
        dst.truncate(offset+m['new_size'])
        if header:
            for task in jobs:
                dst.write(struct.pack('<40Q',*task))
    # Check actual bytes on disk, including all old padding and both new holes.
    with source.open('rb') as src, dest.open('rb') as dst:
        for x,y,length in runs:
            src.seek(offset+x)
            dst.seek(offset+y)
            for pos in range(0,length,4<<20):
                count=min(4<<20,length-pos)
                require(src.read(count)==dst.read(count),'Projection data changed')
        for x,y in [(a,m['new']),(m['new']+n,lm+n),(m['old_size'],b)]:
            dst.seek(offset+x)
            require(dst.read(y-x)==bytes(y-x),'Nonzero padding')


def layout(work, shape, align):
    src=work/'graphs'/shape
    dest=work/'inputs'/(shape+('+page' if align else '+gamma'))
    original=read(src/'manifest.json')
    contract(original['config'],shape)
    if Storage(original['checks']).by_name['lm_head']['address']%4096==0:
        print(shape,'aligned already')
        return
    reserve_space(work,5)
    meta=deepcopy(original)
    header,jobs=read_tasks(src/'program.bin')
    m=relocate(meta,jobs,header[3],align)
    graph=Dependencies(jobs,Storage(meta['checks']),meta['config']['workers'])
    graph.check_coverage(meta['config'],{})
    graph.add_lanes()
    graph.check_schedule(src)
    graph.check_residency(src)
    dest.mkdir()
    image(src/'program.bin',dest/'program.bin',m,header,jobs)
    image(src/'golden.bin',dest/'golden.bin',m)
    require(read_tasks(dest/'program.bin')==((*header[:3],m['new_size']),jobs),'Task drift')
    for f in plan_files(src):
        os.link(f,dest/f.name)
    write(dest/'manifest.json',meta)
    write(dest/'layout.json',dict(**m,source=str(src),inverse_exact=True))
    freeze(dest)
    print(shape,m,flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('shapes',nargs='+',choices=SHAPES)
    p.add_argument('--work',type=Path,default=WORK)
    p.add_argument('--gamma-only',action='store_true')
    args=p.parse_args()
    for shape in args.shapes:
        layout(args.work.resolve(),shape,not args.gamma_only)
