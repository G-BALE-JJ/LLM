"""Build a self-contained timing explorer from the audited LM task tables."""
import argparse
from pathlib import Path
import json

from audit import rows
from graph import require

FIELDS = ['worker','wave','dispatch','first_mac','last_mac_done','write_request','worker_end','retire']


def dataset(directories):
    out = {}
    for path in directories:
        run = {}
        for row in rows(path/'summary.csv'):
            name = row.get('plan_case') or row['case']
            if not name.startswith('s1024'):
                continue
            key = name.replace(':','-')
            r = {k:int(row[k]) for k in ('ttft','lm_start','lm_span','post_lm','lm_last_worker')}
            r['jobs'] = []
            run[key] = r
        for row in rows(path/'lm_workers.csv'):
            key = (row.get('plan_case') or row['case']).replace(':','-')
            if key in run:
                run[key]['jobs'].append([int(row[k]) if row[k] else None for k in FIELDS])
        for name, record in run.items():
            jobs = record['jobs']
            require(len(jobs)==32 and {(r[0],r[1]) for r in jobs} ==
                    {(w,m) for w in range(16) for m in (1,2)}, 'Incomplete LM coverage')
            require(max(r[-1] for r in jobs)-record['lm_start']==record['lm_span'] and
                    record['lm_start']-1+record['lm_span']+record['post_lm']==record['ttft'],
                    'TTFT accounting')
            require(name not in out or out[name]==record, 'Inconsistent duplicate')
            out[name] = record
    return out


def build(paths, output):
    data = dataset(paths)
    require('s1024-base' in data and 's1024-dma' in data,'Missing paired controls')
    template = Path(__file__).with_name('lm_view.html').read_text()
    payload = json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')
    with output.open('x') as f:
        f.write(template.replace('/* AUDITED_DATA */{}',payload))
    print(len(data),'audited timelines')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('audits', type=Path, nargs='+')
    args = parser.parse_args()
    build(args.audits,args.output)
