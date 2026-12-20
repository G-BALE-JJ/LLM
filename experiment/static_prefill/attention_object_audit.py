"""Audit Attention continuation candidates and fallback reasons from a completed SST run."""
import argparse,csv,json
from collections import Counter
from pathlib import Path

def main(run):
 p=Path(run)
 c=json.load(open(p/'manifest.json'))['config']; att=list(csv.DictReader(open(p/'trace.csv.ltcm.csv.attention.csv')))
 mgr=list(csv.DictReader(open(p/'trace.csv.ltcm.csv')))
 out={'run':p.name,'config':{k:c.get(k) for k in ('ltcm_page_bytes','ltcm_directory_entries','ltcm_segments','ltcm_attention_admission','ltcm_attention_directory_headroom')},'continuations':len(att),'local':sum(r['local']=='1' for r in att),'hbm_bytes':sum(int(r['consumer_hbm_bytes']) for r in att),'rejections':{k:sum(int(r[k]) for r in att) for k in ('directory_rejects','page_rejects','segment_rejects','busy_deferrals','retries')},'read_cycles':sum(int(r['consumer_read_cycles']) for r in att)}
 out['attention_trace_by_worker']=Counter(r['worker'] for r in att)
 out['fallback_rows']=[{k:r[k] for k in ('producer','consumer','worker','local','directory_rejects','page_rejects','segment_rejects','busy_deferrals','retries','consumer_hbm_bytes')} for r in att if r['local']!='1' or any(int(r[k]) for k in ('directory_rejects','page_rejects','segment_rejects'))]
 print(json.dumps(out,indent=2,sort_keys=True,default=dict))
if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('run');args=ap.parse_args(); main(args.run)
