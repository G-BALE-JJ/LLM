"""Join sealed M4 runs with historical controls after the isolated campaign."""
import argparse
import csv
from pathlib import Path

from .metrics import admission_busy, transformer_body
from .registry import PROJECT, read, write


RESULTS = PROJECT/'experiment/results'
HISTORICAL = (
    ('codesign_gate_20261221', 's1024_preflight.json', 'hashes',
     {'B0':'B0','B1':'B1','B2':'B2-d72','B3':'B3','Ref':'Ref'}),
    ('ltcm_slot_reuse_sst_20261223', 'preflight.json', 'hashes', {'on':'Ref-on'}),
    ('ours_v3_holdout_20261222', 'preflight.json', 'library_sha256', {'Ours-v3':'Ours-v3'}),
)
MATCH_FIELDS = ('ttft_cycles','hbm_read_bytes','hbm_write_bytes','hbm_total_bytes',
                'page_misses','dir_misses','seg_misses','admission_pages','admission_dir','admission_seg')


def classify_ideal_rejection(record):
    if record['case']!='B2-d128-ideal' or record['status']!='FAILED':
        return record
    for line in (Path(record['path'])/'sst.log').read_text().splitlines():
        if line.startswith('FATAL:') and 'RTL timing requires 4 KiB with 64/96 entries' in line:
            pins=read(Path(record['path'])/'provenance.json')['libraries']
            return record | dict(status='REJECTED_UNCALIBRATED_RTL_GEOMETRY',runner_status='FAILED',
                reason=line,sensitivity_only=True,hardware_qualified=False,
                build_libgolem_sha256=pins['libgolem.so'],build_libhybrid_sha256=pins['libhybrid.so'])
    return record


def table(path, rows, *, mode='x'):
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with path.open(mode,newline='') as f:
        output=csv.DictWriter(f,fieldnames=fields)
        output.writeheader()
        output.writerows(rows)


def with_busy(row):
    path=Path(row.get('path',''))/'trace.csv.admission.csv'
    if row['status'].startswith('PASS') and path.is_file() and row.get('segments') not in (0,'0'):
        return row | dict(admission_busy_attempts=admission_busy(path.parent))
    return row


def historical_rows():
    for batch, pin, hashes, rename in HISTORICAL:
        base=RESULTS/batch
        pins={Path(name).name: value for name,value in read(base/pin)[hashes].items()}
        with (base/'summary.csv').open() as stream:
            for row in csv.DictReader(stream):
                shape='s'+row['shape'].removeprefix('s')
                if shape not in ('s512','s1024') or row['case'] not in rename:
                    continue
                origin=Path(row['path'])
                config=read(origin/'manifest.json')['config']
                result={k:v for k,v in row.items() if k}
                if (origin/'program.bin').is_file() and (origin/'trace.csv.tasks.csv').is_file():
                    result.update(transformer_body(origin,origin/'program.bin'))
                resident=row.get('published_resident_avg_bytes','N/A')
                if resident not in ('N/A',''):
                    result.update(effective_sram_utilization_pct=100*float(resident)/(2<<20),
                                  effective_sram_scope=row['published_scope']+' / per-worker GM capacity')
                yield with_busy(result | dict(workload_id=shape,case=rename[row['case']],origin=batch,
                    build_libgolem_sha256=pins['libgolem.so'],build_libhybrid_sha256=pins['libhybrid.so'],
                    hardware_qualified=True,sensitivity_only=False,
                    attention_directory_headroom=config.get('ltcm_attention_directory_headroom'),
                    directory_entries=config.get('ltcm_directory_entries'),segments=config.get('ltcm_segments'),
                    page_bytes=config.get('ltcm_page_bytes'),
                    reused_historical_result=row.get('reused',''),source_path=str(origin)))


def differences(current, prior, campaign):
    comparison={}
    for new in current:
        if new['case']!='Ours-SW' or not new['status'].startswith('PASS'):
            continue
        shape=new['workload_id']
        old=next(r for r in prior if r['case']=='Ours-v3' and r['workload_id']==shape)
        new_path,old_path=Path(new['path']),Path(old['path'])
        new_manifest,old_manifest=(read(p/'manifest.json') for p in (new_path,old_path))
        new_config,old_config=(m['config'] for m in (new_manifest,old_manifest))
        config_diff={k:[old_config.get(k),new_config.get(k)] for k in sorted(new_config.keys()|old_config.keys())
                     if old_config.get(k)!=new_config.get(k)}
        code_provenance=read(old_path/'provenance.json')['sha256']
        known_assets={Path(k).name:v for k,v in code_provenance.items() if Path(k).name in ('program.bin','golden.bin')}
        exact=read(new_path/'plan_seal.json')['files']
        plan_origin=RESULTS/'ours_v3_holdout_20261222/plans'/f'{shape}-Ours-v3'
        from .registry import digest
        plan_equal={p.name:digest(p)==exact[p.name] for p in plan_origin.glob('*.bin') if p.name in exact}
        comparison_fields=('dispatch_cycle','retire_cycle','worker','allocator_busy_denials')
        traces=[]
        for folder in (old_path,new_path):
            with (folder/'trace.csv.tasks.csv').open() as stream:
                traces.append({int(r['task']): {k:r[k] for k in comparison_fields}
                               for r in csv.DictReader(stream)})
        old_tasks,new_tasks=traces
        changed=[i for i in old_tasks.keys() & new_tasks.keys() if old_tasks[i]!=new_tasks[i]]
        first=min(changed,key=lambda i:min(int(old_tasks[i]['dispatch_cycle']),
                                          int(new_tasks[i]['dispatch_cycle']))) if changed else None
        comparison[shape]=dict(
            deltas={k:int(new[k])-int(old[k]) for k in MATCH_FIELDS if str(new.get(k)).isdigit() and str(old.get(k)).isdigit()},
            historical_build=old['build_libhybrid_sha256'],new_build=new['build_libhybrid_sha256'],
            historical_results_path=str(old_path),historical_reuse=old['reused_historical_result'],
            same_program_sha256=known_assets.get('program.bin')==exact.get('program.bin'),
            plan_binary_equality=plan_equal,configuration_old_new=config_diff,
            common_tasks_with_timeline_difference=len(changed),
            missing_task_ids_old_new=[len(new_tasks.keys()-old_tasks.keys()),len(old_tasks.keys()-new_tasks.keys())],
            first_changed_task=None if first is None else dict(task=first,old=old_tasks[first],new=new_tasks[first]),
            caution='Differences under a changed build or workload configuration are observational. No unapproved SST replay was used to isolate individual causes.')
    write(campaign/'ours_sw_historical_check.json',comparison)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('campaign',type=Path)
    args=p.parse_args()
    m=read(args.campaign/'acceptance.json')
    current=[with_busy(classify_ideal_rejection(r)) | dict(origin='M4-EVAL-01') for r in m['cases']]
    for result in current:
        if result['status']=='REJECTED_UNCALIBRATED_RTL_GEOMETRY':
            write(Path(result['path'])/'pair_result.json',result)
    prior=list(historical_rows())
    table(args.campaign/'paired_comparison.csv',current+prior)
    table(args.campaign/'summary.csv',current,mode='w')
    write(args.campaign/'evaluation_acceptance.json',m | dict(cases=current))
    differences(current,prior,args.campaign)


if __name__=='__main__':
    main()
