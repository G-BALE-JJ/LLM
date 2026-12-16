"""Compile the full 64x512 Gate/Up blocks in contiguous producer order."""
import json
import shutil
import struct
from types import SimpleNamespace

import numpy as np
from dataflow_plan import plan


def save_packed(model,path):
    path.mkdir()
    manifest=json.loads((model.source/'manifest.json').read_text())
    cfg=model.config
    assert cfg['prompt']==1024 and cfg['intermediate']==8192 and not cfg['decode']
    for name in ('program.bin','golden.bin'):
        shutil.copyfile(model.source/name,path/name)
    with (path/'program.bin').open('r+b') as f:
        offset=32+len(model.initial)
        f.seek(offset)
        tasks=[list(t) for t in struct.iter_unpack('<40Q',f.read())]
        for t in manifest['checks']:
            if not t['name'].startswith('prefill.') or not t['name'].endswith(('.gate','.up')):
                continue
            start=t['address']
            assert (t['rows'],t['cols'],t['rs'],t['cs'])==(1024,8192,16384,2)
            for name in ('program.bin','golden.bin'):
                data=np.memmap(path/name,dtype='<u2',mode='r+',offset=start+(32 if name=='program.bin' else 0),
                               shape=(16,64,16,512))
                data[:]=data.swapaxes(1,2).copy().reshape(data.shape)
                data.flush()
                del data
            writers=readers=0
            for task in tasks:
                for field in (4,5,6):
                    pos=task[field]-start
                    if not 0<=pos<1024*16384:
                        continue
                    row,col=divmod(pos,16384)
                    assert col%1024==0 and task[8]==512
                    if field==6:
                        assert task[3]==1 and task[7]==64 and row%64==0
                        writers+=1
                    else:
                        assert task[3]==2 and task[16]==6 and task[7]==16 and row%16==0
                        readers+=1
                    task[field]=start+row//64*64*16384+col*64+row%64*1024
                    task[2*field+2]=1024
            assert (writers,readers)==(256,1024)
            t.update(rows=16384,cols=512,rs=1024)
        f.seek(offset)
        for task in tasks:
            f.write(struct.pack('<40Q',*task))
    graph=SimpleNamespace(tasks=tasks,config=cfg,cache_records=manifest['cache'],workers=cfg['workers'],
                          checks=[(t['name'],SimpleNamespace(**t)) for t in manifest['checks']])
    manifest['dataflow']=plan(graph,path)
    assert (path/'schedule.bin').read_bytes()==(model.source/'schedule.bin').read_bytes()
    manifest['config']=cfg
    (path/'manifest.json').write_text(json.dumps(manifest)+'\n')
    return path/'program.bin'
