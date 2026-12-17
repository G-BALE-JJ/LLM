"""Lossless file pack and verification. No file removal operation."""
import os, sys, json, csv, ctypes as c, hashlib, threading, shutil, argparse
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
w=Path(__file__).resolve().parent
root=w.parents[2]
sha=hashlib.sha256
block=1<<20
z=c.CDLL('libzstd.so.1')
for fn in ('ZSTD_compress','ZSTD_decompress'):
 f=getattr(z,fn)
 f.argtypes=[c.c_void_p,c.c_size_t,c.c_void_p,c.c_size_t]+([c.c_int] if fn=='ZSTD_compress' else [])
 f.restype=c.c_size_t
def require(ok,msg):
 if not ok:raise ValueError(msg)
def source(row):
 path=root/row['path']
 s=path.lstat()
 require(path.resolve()==path and path.is_file() and s.st_nlink==1 and
  [s.st_dev,s.st_ino,s.st_size,s.st_blocks*512,s.st_mtime_ns]==[int(row[k]) for k in ('device','inode','size','blocks_bytes','mtime_ns')],path)
 return path
def pack(lists):
 rows=[r for k in lists for r in csv.DictReader((w/(k+'.csv')).open())]
 lock=threading.Lock()
 index={}
 def save(row):
  path=source(row)
  blocks=[];h=sha()
  with path.open('rb') as stream:
   size=32 if path.name=='program.bin' else block
   while data:=stream.read(size):
    size=block
    h.update(data)
    key=sha(data).hexdigest()
    blocks.append(key)
    if key in index:continue
    buf=c.create_string_buffer(block+65536)
    n=z.ZSTD_compress(buf,len(buf),data,len(data),2)
    require(0<n<=len(buf),'compression failed')
    with lock:
     if key in index:continue
     if len(index)%1000==0:require(shutil.disk_usage(w).free>16*2**30,'low space')
     pos=out.tell();out.write(buf[:n])
     index[key]=[pos,n,len(data)]
  source(row)
  return dict(row,blocks=blocks,sha256=h.hexdigest())
 with (w/'data.zst').open('xb') as out,ThreadPoolExecutor(10) as pool:
  result=[]
  for i,item in enumerate(pool.map(save,rows),1):
   result.append(item)
   if i%50==0:print(i,len(rows),round(out.tell()/2**30,2),'GiB',flush=True)
  out.flush();os.fsync(out.fileno())
 with (w/'index.json').open('x') as f:
  json.dump(dict(lists=lists,files=result,chunks=index),f,separators=(',',':'))
  f.flush();os.fsync(f.fileno())
 print(len(rows),len(index),'packed',flush=True)
def recover(mode,prefix):
 idx=json.loads((w/'index.json').read_text())
 selected=[r for r in idx['files'] if not prefix or r['path']==prefix or r['path'].startswith(prefix.rstrip('/')+'/')]
 require(selected,'No matching paths')
 def one(row):
  p=root/row['path']
  require(p.resolve()==p and p.is_relative_to(root/'experiment/results'),p)
  h=sha();total=0
  buf=c.create_string_buffer(block)
  with (p.open('xb') if mode=='restore' else nullcontext()) as f:
   for key in row['blocks']:
    pos,n,l=idx['chunks'][key]
    data=os.pread(fd,n,pos)
    require(len(data)==n and z.ZSTD_decompress(buf,block,data,n)==l,key)
    raw=buf[:l];total+=l;h.update(raw)
    if f:
     if raw.count(0)==l:f.seek(l,1)
     else:f.write(raw)
   require(h.hexdigest()==row['sha256'] and total==int(row['size']),p)
   if f:f.truncate(total)
  return row['path'],h.hexdigest()
 if mode=='restore':
  require(prefix,'Specify one run or file')
  require(not any(os.path.lexists(root/r['path']) for r in selected),'Target exists')
  require(shutil.disk_usage(root).free>sum(int(r['size']) for r in selected),'Insufficient space')
 with (w/'data.zst').open('rb') as archive, ThreadPoolExecutor(10) as pool:
  fd=archive.fileno();done={}
  for i,(name,h) in enumerate(pool.map(one,selected),1):
   done[name]=h
   if i%100==0:print(i,len(selected),flush=True)
 if mode=='certify':
  require(not prefix,'Partial verification')
  with (w/'verified.json').open('x') as f:json.dump(done,f)
 print(mode,len(done),'matched',flush=True)
if __name__=='__main__':
 mode=sys.argv[1]
 if mode=='pack':pack(sys.argv[2])
 elif mode in ('check','certify','restore'):recover(mode,sys.argv[2] if len(sys.argv)>2 else '')
 else:raise ValueError(mode)
