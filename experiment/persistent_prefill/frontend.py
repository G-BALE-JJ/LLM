"""Static descriptors for d64 pure Prefill. No run-time address permutation."""
from collections import defaultdict
import json
import shutil
import struct
from types import SimpleNamespace

import numpy as np
from dataflow_plan import plan


def pack_q(tasks, checks, cfg):
    if cfg['decode'] or cfg['dim'] != 64 or cfg.get('persistent_q_packed'):
        raise ValueError('Expected ordinary pure Prefill d64 layout')
    layouts=[]
    for t in checks:
        if not t['name'].endswith('.qr'):
            continue
        start, rows, stride = t['address'], t['rows'], t['rs']
        if (rows,stride,t['cols'],t['cs'],t['elem']) != (
                cfg['prompt'],128*cfg['heads'],64*cfg['heads'],2,2):
            raise ValueError('Unsupported Q layout')
        end=start+rows*stride
        written=set()
        for task in tasks:
            if start<=task[6]<end:
                if (task[3],task[16],task[8],task[14],task[15])!=(2,1,64,stride,2):
                    raise ValueError('Unexpected Q producer')
                base,step=6,14
            elif start<=task[4]<end:
                if (task[3],task[16],task[9],task[10],task[11])!=(1,1,64,stride,2):
                    raise ValueError('Unexpected Q consumer')
                base,step=4,10
            else:
                continue
            row,col=divmod(task[base]-start,stride)
            if col%128 or row+task[7]>rows:
                raise ValueError('Q tile crosses a head')
            offset=col//128*rows+row
            tile=set(range(offset,offset+task[7]))
            if base==6:
                if written & tile:
                    raise ValueError('Overlapping Q writes')
                written.update(tile)
            elif not tile<=written:
                raise ValueError('Q read before producer')
            task[base]=start+offset*128
            task[step]=128
        if len(written)!=cfg['heads']*rows:
            raise ValueError('Incomplete Q coverage')
        layouts.append((start,rows,cfg['heads']))
        t.update(rows=rows*cfg['heads'],cols=64,rs=128)
    if len(layouts)!=cfg['layers']:
        raise ValueError('Missing layer')
    return layouts


def workspace_groups(tasks, schedule):
    """Only private B scratch of serial QK/PV tasks. Exclude outputs and Down."""
    with schedule.open('rb') as f:
        def word():
            return struct.unpack('<Q',f.read(8))[0]
        if word()!=len(tasks):
            raise ValueError('Schedule length mismatch')
        pending={}
        groups=[]
        for i,t in enumerate(tasks):
            deps={word() for _ in range(word())}
            w=t[1]
            if t[2] or t[3]!=1 or t[16] not in (1,2):
                continue
            current=pending.get(w)
            if not current or current[-1] not in deps:
                current=[]
                pending[w]=current
                groups.append(current)
            current.append(i)
    return [dict(worker=tasks[g[0]][1],role='B',bytes=32768,
                 allocate=g[0],release_after_ack=g[-1],tasks=g)
            for g in groups if len(g)>1]


class Frontend:
    def __init__(self,model):
        self.source=model.source
        self.config=dict(model.config,frontend_head_major_q=True)
        self.manifest=json.loads((self.source/'manifest.json').read_text())
        self.initial=model.initial
        self.workers=self.config['workers']
        self.cache_records=self.manifest['cache']
        with (self.source/'program.bin').open('rb') as f:
            header=struct.unpack('<4Q',f.read(32))
            f.seek(header[3],1)
            self.tasks=[list(x) for x in struct.iter_unpack('<40Q',f.read(header[2]*320))]
        self.layouts=pack_q(self.tasks,self.manifest['checks'],self.config)
        self.checks=[(t['name'],SimpleNamespace(**t)) for t in self.manifest['checks']]

    def save(self,path):
        path.mkdir()
        for name in ('program.bin','golden.bin'):
            target=path/name
            shutil.copyfile(self.source/name,target)
            for start,rows,heads in self.layouts:
                data=np.memmap(target,dtype='u1',mode='r+',offset=start+(32 if name=='program.bin' else 0),
                               shape=(rows,heads,128))
                data.reshape(heads,rows,128)[:]=data.transpose(1,0,2).copy()
                data.flush()
                del data
        with (path/'program.bin').open('r+b') as f:
            f.seek(32+len(self.initial))
            for t in self.tasks:
                f.write(struct.pack('<40Q',*t))
        self.manifest['dataflow']=plan(self,path)
        self.manifest['config']=self.config
        (path/'manifest.json').write_text(json.dumps(self.manifest)+'\n')
        groups=workspace_groups(self.tasks,path/'schedule.bin')
        (path/'workspace_plan.json').write_text(json.dumps(groups)+'\n')
        return path/'program.bin'
