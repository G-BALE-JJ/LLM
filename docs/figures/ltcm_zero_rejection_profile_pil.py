import csv,json
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
ROOT=Path(__file__).resolve().parents[2]; OLD=ROOT/'experiment/results/v02_pipeline_20261218_01/runs/s1024-direct+static+page+dma'; NEW=ROOT/'experiment/results/ltcm_zero_20261220_01/runs/s1024-d72-static-w2-k6-r1-g0'; runs=[('Previous direct + static + page + DMA',OLD,(49,92,145)),('Zero rejection: 72 entries / 4 segments / k6',NEW,(177,75,26))]
W,H=1600,1000; im=Image.new('RGB',(W,H),'white');d=ImageDraw.Draw(im); font=ImageFont.load_default();
def text(x,y,s,fill=(35,39,46),scale=1): d.text((x,y),s,fill=fill,font=font)
def perf(p):return json.load(open(p/'performance.json'))
def data(p):
 q=list(csv.DictReader(open(p/'trace.csv.ltcm_samples.csv')));end=perf(p)['token_ready_cycles'][0];start=perf(p)['request_start_cycle'];by={}
 for r in q:
  c=int(r['cycle']);
  if c<=end:by.setdefault(c,[]).append((int(r['occupied_frames'])*4096,int(r['published_resident_bytes'])))
 xs=sorted(by);return [((x-start)/1e6,sum(a for a,b in by[x])*100/(16*2**21),sum(b for a,b in by[x])*100/(16*2**21)) for x in xs]
def panel(y,title,which):
 d.rectangle((55,y,1545,y+190),outline=(190,195,200));text(75,y+10,title)
 d.line((100,y+160,1510,y+160),fill=(100,105,110));d.line((100,y+35,100,y+160),fill=(100,105,110));
 for k in range(0,101,25):
  yy=y+160-k*1.1;d.line((100,yy,1510,yy),fill=(225,228,230));text(65,yy-5,f'{k}%')
 for label,p,c in runs:
  pts=data(p); vals=[(x,(a,b)[which]) for x,a,b in pts];mx=max([x for x,v in vals]or[1]);
  prev=None
  for x,v in vals:
   xx=100+x/mx*1410; yy=y+160-v*1.1
   if prev:d.line((prev[0],prev[1],xx,yy),fill=c,width=2)
   prev=(xx,yy)
  text(1120,y+15+(0 if c==runs[0][2] else 16),label,c)
text(55,25,'S1024 | TileMC v0.2 Prefill resource profile',scale=2);text(55,50,'All accelerator latency values use cycle. Current configuration uses real SST/HBM/NoC timing.',fill=(85,90,95))
# ttft panel
panel(80,'(a) LTCM allocated pages',0);panel(290,'(b) Published resident LTCM data',1)
y=500;d.rectangle((55,y,1545,y+190),outline=(190,195,200));text(75,y+10,'(c) End-to-end TTFT');d.line((100,y+160,1510,y+160),fill=(100,105,110));
for i,(label,p,c) in enumerate(runs):
 v=perf(p)['ttft_cycles']/1e6;xx=400+i*600;top=y+160-v/6*120;d.rectangle((xx,top,xx+180,y+160),fill=c);text(xx+15,y+170,label,c);text(xx+30,top-20,f'{v:.4f}M cycles',c)
y=710;d.rectangle((55,y,1545,y+220),outline=(190,195,200));text(75,y+10,'(d) HBM traffic and rejection count')
for i,(label,p,c) in enumerate(runs):
 v=perf(p)['prefill'];m=list(csv.DictReader(open(p/'trace.csv.ltcm.csv')));reject=[sum(int(x[k]) for x in m) for k in ('capacity_misses','directory_misses','segment_misses')];xx=380+i*650;d.rectangle((xx,y+60,xx+180,y+145),fill=(76,120,168));d.rectangle((xx+210,y+90,xx+390,y+145),fill=(242,142,43));text(xx,y+150,label,c);text(xx,y+45,f"Read {v['hbm_read_bytes']/1e9:.3f} GB",(76,120,168));text(xx+210,y+75,f"Write {v['hbm_write_bytes']/1e6:.2f} MB",(180,95,30));text(xx,y+180,f'Page/Dir/Seg rejects: {reject[0]}/{reject[1]}/{reject[2]}')
out=ROOT/'docs/figures/ltcm_zero_rejection_profile';im.save(out.with_suffix('.png'));print(out)
