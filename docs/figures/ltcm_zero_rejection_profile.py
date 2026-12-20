"""Full-cycle S1024 profile with operator-colored stage backgrounds."""
import csv,json
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
ROOT=Path(__file__).resolve().parents[2]; OLD=ROOT/'experiment/results/v02_pipeline_20261218_01/runs/s1024-direct+static+page+dma'; NEW=ROOT/'experiment/results/ltcm_zero_20261220_01/runs/s1024-d72-static-w2-k6-r1-g0'
W,H=1800,1050; L,R=120,1720; font=ImageFont.load_default(); im=Image.new('RGB',(W,H),'white');d=ImageDraw.Draw(im)
def perf(p):return json.load(open(p/'performance.json'))
def samples(p):
 q=list(csv.DictReader(open(p/'trace.csv.ltcm_samples.csv'))); end=perf(p)['token_ready_cycles'][0]; start=perf(p)['request_start_cycle'];by={}
 for r in q:
  c=int(r['cycle']);
  if c<=end: by.setdefault(c,[]).append((int(r['occupied_frames'])*4096*100/(16*2**21),int(r['published_resident_bytes'])*100/(16*2**21)))
 return [(c-start,sum(a for a,b in v),sum(b for a,b in v)) for c,v in sorted(by.items())],end-start
def tasks(p):
 q=list(csv.DictReader(open(p/'trace.csv.tasks.csv'))); z={}
 names={'5':'Embedding/RMSNorm','2':'Q/K/V + Projection','3':'RoPE / KV','1':'GEMM + SwiGLU','4':'QK / Softmax / PV','8':'KV Commit','6':'LM Head'}
 for r in q:
  k=r['kind']; a=int(r['dispatch_cycle']);b=int(r['retire_cycle']);z.setdefault(k,[a,b]);z[k]=[min(z[k][0],a),max(z[k][1],b)]
 colors={'5':'#c4ccd8','2':'#b6d6f5','3':'#b6c4ec','1':'#f4ddb0','4':'#cfd2f4','8':'#d9c7e9','6':'#f1c6a8'}
 return [(a,b,names.get(k,'Other'),colors.get(k,'#eeeeee')) for k,(a,b) in z.items()]
def profile(y,title,which):
 d.rectangle((50,y,1750,y+200),outline='#bbc2c9');d.text((70,y+10),title,fill='#202124',font=font)
 for k in range(0,101,25):
  yy=y+170-k*1.35;d.line((L,yy,R,yy),fill='#e1e4e8');d.text((65,yy-5),f'{k}%',fill='#444',font=font)
 for p,c,label in [(OLD,'#315c91','Previous'),(NEW,'#b24b1a','Zero rejection')]:
  pts,end=samples(p); prev=None
  for x,a,b in pts:
   xx=L+x/end*(R-L); yy=y+170-(a if which==0 else b)*1.35
   if prev:d.line((prev[0],prev[1],xx,yy),fill=c,width=2)
   prev=(xx,yy)
  d.text((1350,y+18+(0 if label=='Previous' else 16)),label,fill=c,font=font)
# title
d.text((50,25),'S1024 | TileMC v0.2 Prefill | full accelerator-cycle profile',fill='#202124',font=font);d.text((50,45),'Backgrounds are operator intervals from the current task trace; labels show operator and cycle interval; x-axis is cycle since request admission.',fill='#555',font=font)
# background bands in each plot
for y,title,which in [(75,'(a) TU occupancy / compute utilization',0),(295,'(b) SRAM / LTCM allocated pages',0),(515,'(c) Published resident SRAM',1)]:
 end=perf(NEW)['ttft_cycles'];
 for a,b,n,c in tasks(NEW):
  x1=L+a/end*(R-L);x2=L+b/end*(R-L);d.rectangle((x1,y,x2,y+200),fill=c)
  if x2-x1 > 55:
   label=n if len(n)<=22 else n[:20]+'…'
   cx=(x1+x2)//2
   for yy,txt,col in ((y+25,label,'#30343b'),(y+40,f'{a:,}-{b:,}','#555b63')):
    d.text((cx-len(txt)*3,yy),txt,fill=col,font=font)
 profile(y,title,which)
# TTFT and traffic
y=735;d.rectangle((50,y,1750,y+250),outline='#bbc2c9');d.text((70,y+10),'(d) End-to-end TTFT and HBM traffic',fill='#202124',font=font)
old=perf(OLD);new=perf(NEW);vals=[old['ttft_cycles'],new['ttft_cycles']];mx=max(vals)
for i,(v,c,l) in enumerate(zip(vals,['#315c91','#b24b1a'],['Previous','Zero rejection'])):
 x=350+i*750;h=140*v/mx;d.rectangle((x,y+190-h,x+230,y+190),fill=c);d.text((x,y+200),l,fill=c,font=font);d.text((x,y+175-h),f'{v:,} cycles',fill=c,font=font)
for i,p in enumerate([OLD,NEW]):
 v=perf(p)['prefill']; mgr=list(csv.DictReader(open(p/'trace.csv.ltcm.csv'))); rr=[sum(int(x[k]) for x in mgr) for k in ('capacity_misses','directory_misses','segment_misses')];d.text((900+i*380,y+55),f"HBM read {v['hbm_read_bytes']/1e9:.3f} GB",fill='#315c91',font=font);d.text((900+i*380,y+75),f"HBM write {v['hbm_write_bytes']/1e6:.2f} MB",fill='#ae4718',font=font);d.text((900+i*380,y+98),f'Page/Dir/Seg rejects {rr[0]}/{rr[1]}/{rr[2]}',fill='#333',font=font)
# cycle axis
axis=1000;d.line((L,axis,R,axis),fill='#555'); end=perf(NEW)['ttft_cycles'];
for i in range(9):
 x=L+i/8*(R-L);d.line((x,axis,x,axis+8),fill='#555');d.text((x-18,axis+12),f'{int(end*i/8):,}',fill='#444',font=font)
d.text((850,1040),'Accelerator cycles since request admission',fill='#333',font=font)
out=ROOT/'docs/figures/ltcm_zero_rejection_profile';im.save(out.with_suffix('.png'));print(out)
