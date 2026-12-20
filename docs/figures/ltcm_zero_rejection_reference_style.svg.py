import csv,json,html,re
from pathlib import Path
R=Path(__file__).resolve().parents[2]; P=R/'experiment/results/ltcm_zero_20261220_01/runs/s1024-d72-static-w2-k6-r1-g0'; W,H=1600,950;L,RX=70,1540
ops=[('Embedding','#c4ccd8'),('L0 RMSNorm','#bedbd1'),('L0 Q/K/V','#b6d6f5'),('L0 RoPE/KV','#b6c4ec'),('L0 QK/Softmax/PV','#cfd2f4'),('L0 GEMM + SwiGLU','#f4ddb0'),('L0 Down','#f2d4d4'),('LM Head','#f1c6a8')]
def rows(f):return list(csv.DictReader(open(f)))
perf=json.load(open(P/'performance.json')); end=perf['ttft_cycles']; tasks=rows(P/'trace.csv.tasks.csv'); spans={}
for r in tasks:
 k={'5':'Embedding','2':'L0 Q/K/V','3':'L0 RoPE/KV','4':'L0 QK/Softmax/PV','1':'L0 GEMM + SwiGLU','6':'LM Head'}.get(r['kind'],'L0 Down'); a=int(r['dispatch_cycle']);b=int(r['retire_cycle']); spans[k]=[min(spans.get(k,[a,b])[0],a),max(spans.get(k,[a,b])[1],b)]
# Exact TU occupancy from the same RESOURCE_INTERVAL integration used by metrics.py.
intervals=[]
for line in (P/'sst.log').open(errors='ignore'):
 if line.startswith('[RESOURCE_INTERVAL] domain=array resource=compute '):
  a=re.search(r'start_tick=(\d+)',line);b=re.search(r'done_tick=(\d+)',line);n=re.search(r'client=(\d+)',line)
  if a and b and n: intervals.append((int(a.group(1)),int(b.group(1)),int(n.group(1))))
# 65,536-cycle bins, mean and peak active TU occupancy
TUBINS=[]
for st in range(0,end,65536):
 en=min(end,st+65536); changes={};
 for a,b,n in intervals:
  lo=max(a,st*1000);hi=min(b,en*1000)
  if lo<hi: changes[lo]=changes.get(lo,0)+n;changes[hi]=changes.get(hi,0)-n
 active=last=integral=peak=0
 for t,delta in sorted(changes.items()): integral+=(t-last)*active;peak=max(peak,active);active+=delta;last=t
 TUBINS.append((st,100*integral/((en-st)*1024*1000),100*peak/1024))
# plotting source samples
samp=rows(P/'trace.csv.ltcm_samples.csv')
# TU occupancy from actual SST RESOURCE_INTERVAL records, not a fixed estimate.
import re
ints=[]
for line in (P/'sst.log').read_text(errors='ignore').splitlines():
 if line.startswith('[RESOURCE_INTERVAL] domain=array resource=compute '):
  a=re.search(r'start_tick=(\d+)',line);b=re.search(r'done_tick=(\d+)',line)
  if a and b: ints.append((int(a.group(1))//1000,int(b.group(1))//1000))
# occupancy per 4096-cycle bin across 16*64 TUs
bins=[]
for start in range(0,end,65536):
 stop=min(end,start+65536); busy=sum(max(0,min(stop,b)-max(start,a)) for a,b in ints); bins.append((start,100*busy/(stop-start)/1024))
tux=[a for a,v in bins]; tuv=[v for a,v in bins]
# sampled current series
x=[];alloc=[];pub=[]
for c in sorted(set(int(r['cycle']) for r in samp)):
 z=[r for r in samp if int(r['cycle'])==c];x.append(c);alloc.append(sum(int(r['occupied_frames'])*4096 for r in z)*100/(16*2**21));pub.append(sum(int(r['published_resident_bytes']) for r in z)*100/(16*2**21))
S=['<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="950" viewBox="0 0 1600 950"><style>text{font-family:Arial;font-size:12px;fill:#222}.title{font-size:20px;font-weight:bold}.small{font-size:10px}.axis{stroke:#555}.grid{stroke:#ddd}.band{opacity:.7}</style>','<rect width="100%" height="100%" fill="white"/>',f'<text x="800" y="25" text-anchor="middle" class="title">S1024 | Prefill resource profile | zero-rejection configuration</text>',f'<text x="800" y="43" text-anchor="middle" class="small">LTCM_MODE=FULLY_PIPELINED, 72 entries, 4 segments, 4 KiB pages | x-axis: accelerator cycles</text>']
# top operator strip and panels
for y,title in [(70,'Operator timeline'),(115,'TU compute occupancy'),(315,'LTCM allocated pages'),(515,'Published resident SRAM')]:
 S.append(f'<text x="75" y="{y-8}">{title}</text>')
 for k,c in ops:
  if k not in spans:continue
  a,b=spans[k];x1=L+a/end*(RX-L);x2=L+b/end*(RX-L);S.append(f'<rect x="{x1:.1f}" y="{y}" width="{max(2,x2-x1):.1f}" height="{35 if y==70 else 170}" fill="{c}" class="band"/>');S.append(f'<text x="{(x1+x2)/2:.1f}" y="{y+20}" text-anchor="middle" class="small">{html.escape(k)}</text>')
 if y>70:
  S.append(f'<line x1="{L}" y1="{y+170}" x2="{RX}" y2="{y+170}" class="axis"/>')
  for q in range(0,101,25):S.append(f'<text x="45" y="{y+174-q*1.7}">{q}%</text>')
# lines
def path(vals,y,scale=1):return ' '.join(('M' if i==0 else 'L')+f' {L+x/end*(RX-L):.1f} {y+170-v*scale:.1f}' for i,(x,v) in enumerate(zip(x,vals)))
tux=[a for a,b,c in TUBINS]; tum=[b for a,b,c in TUBINS]; tup=[c for a,b,c in TUBINS]
S+= [f'<path d="{path(tum,115,1.7)}" fill="none" stroke="#315c91" stroke-width="1.2"/><path d="{path(tup,115,1.7)}" fill="none" stroke="#b24b1a" stroke-width="1.2"/><path d="{path(alloc,315,1.7)}" fill="none" stroke="#315c91" stroke-width="1.5"/><path d="{path(pub,515,1.7)}" fill="none" stroke="#b24b1a" stroke-width="1.5"/>']
# TU use actual occupancy approximation from LTCM trace unavailable, draw allocated proxy label rather than invent
S += [f'<text x="1200" y="105" fill="#315c91">TU mean</text><text x="1270" y="105" fill="#b24b1a">TU peak</text><text x="1200" y="305" fill="#315c91">LTCM allocated</text>',f'<text x="1200" y="505" fill="#b24b1a">Published resident</text>']
for q in range(0,9):
 xx=L+q/8*(RX-L);S.append(f'<line x1="{xx:.1f}" y1="70" x2="{xx:.1f}" y2="690" class="grid"/><text x="{xx:.1f}" y="720" text-anchor="middle">{int(end*q/8):,}</text>')
S += ['<text x="800" y="745" text-anchor="middle">Accelerator cycles since request admission</text>','</svg>'];(R/'docs/figures/ltcm_zero_rejection_reference_style.svg').write_text('\n'.join(S))
