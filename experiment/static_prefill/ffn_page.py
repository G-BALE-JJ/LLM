"""Cross the existing B3–B6 FFN decisions with the verified S1024 LM page layout."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

from campaign import ROOT, setup, run, private_nodes, accepted, read, write, digest, plan_files
from dataflow_plan import plan
from ffn_planner import bind
from graph import read_tasks, require
from matched_l1 import MODE
from tu_l1 import settings, Frozen


class PagedPlan(Frozen):
    """Use the relocated program and oracle. Rebuild all reader lists before simulation."""
    def __init__(self, page, original, decision):
        super().__init__(page,MODE)
        self.tasks = read_tasks(page/'program.bin')[1]
        self.workers = self.config['workers']
        self.checks = [(s['name'],SimpleNamespace(**s)) for s in self.manifest['checks']]
        self.cache_records = self.manifest['cache']
        self.skip_residency = set(self.manifest['dataflow']['ffn_hbm']) ^ set(decision)
        self.skip_exchanges = set(read(original/'compile.json')['omitted_replicas'])

    def save(self, path):
        path.mkdir()
        for name in ('program.bin','golden.bin'):
            os.link(self.source/name,path/name)
        self.manifest['dataflow'] = plan(self,path)
        self.manifest['dataflow']['ffn_hbm'] = sorted(self.skip_residency)
        require(digest(path/'schedule.bin') == self.hashes['schedule.bin'],'Changed schedule')
        write(path/'manifest.json',self.manifest)
        write(path/'schedule_env.json',{k:v for k,v in os.environ.items()
                                        if k.startswith(('HYBRID_','GOLEM_'))})
        return path/'program.bin'


def prepare(work, planner, placement):
    work.mkdir(parents=True, exist_ok=True)
    require(not any(work.iterdir()), 'Use a fresh design path')
    design = read(planner/'design.json')
    src = Path(design['base'])/'inputs/s1024'
    page = placement/'graphs/s1024-page'
    require(read(page/'placement.json')['source_hashes']==read(src/'hashes.json'),
            'Different source')
    plans = read(planner/'search.json')['plans']
    cases = {}
    for policy in ('b4','b5','b6'):
        ids = bind(src,plans,policy)
        for dma in (False,True):
            suffix = '+dma' if dma else ''
            original = (design['cases']|design['controls'])['s1024:'+policy+suffix]
            require(original['toggled']==ids, 'Changed FFN decisions')
            cases[policy+suffix] = dict(toggled=ids, policy=policy, dma=dma)
    for name in ('logs','runs'):
        (work/name).mkdir()
    write(work/'design.json',dict(cases=cases,planner=str(planner),placement=str(placement),
          original=str(src),source=str(page),page_hash=digest(page/'hashes.json'),
          prior_design=digest(planner/'design.json'),script=digest(Path(__file__))))


def execute(work, name):
    cfg = read(work/'design.json')
    spec = cfg['cases'][name]
    source = Path(cfg['source'])
    require(cfg['script']==digest(Path(__file__)) and digest(source/'hashes.json')==cfg['page_hash']
            and digest(Path(cfg['planner'])/'design.json')==cfg['prior_design'], 'Input drift')
    control = Path(cfg['placement'])/'runs'/('s1024-page-'+('dma' if spec['dma'] else 'base'))
    require(accepted(control), 'Missing B3 page control')
    setup(work)
    os.environ.update(settings(MODE))
    provenance = read(control/'provenance.json')
    for p,h in provenance['sha256'].items():
        if p.endswith(('.so','.cc','.h','.cpp','.yaml','.sv','.py')):
            require(digest(ROOT/p)==h,'Build drift '+p)
    libs = [Path(p) for p in provenance['library_paths']]
    run.build = lambda:libs[0]
    run.network_libraries = lambda:libs[1:]
    run.prepare_hbm = partial(private_nodes,init_control=control)
    model = PagedPlan(source,Path(cfg['original']),spec['toggled'])
    if spec['dma']:
        model.config['persistent_weights']=2
    target = work/'runs'/('s1024-page-'+name)
    res = run.run_prepared(model,target,sim_timeout=10800,max_cycles=10**10)
    require(res['passed'] and res['cache_exact'] and res['architecture_audit']=='PASS'
            and res['bitwise_tensors']==res['total_tensors'] and res['performance']['accounting_closed'],
            'Invalid page crossover')
    for f in ('schedule_env.json','resolved_network.json'):
        require(read(target/f)==read(control/f), 'Hardware configuration changed')
    require(read(target/'manifest.json')['config']==read(control/'manifest.json')['config'],'Policy drift')
    hashes = read(target/'provenance.json')['sha256']
    libraries = {Path(k).name:h for k,h in hashes.items() if k.endswith('.so')}
    require(libraries==read(control/'complete.json')['libraries'], 'Hardware changed')
    write(target/'complete.json',dict(case='s1024-page:'+name,cycles=res['performance']['ttft_cycles'],
          inputs=model.hashes,plans={p.name:digest(p) for p in plan_files(target)},libraries=libraries,
          script=cfg['script'],design=digest(work/'design.json')))
    print(name,res['performance']['ttft_cycles'],'cycles')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('--placement',type=Path)
    parser.add_argument('--planner',type=Path)
    parser.add_argument('--design',action='store_true')
    parser.add_argument('--one',help=argparse.SUPPRESS)
    parser.add_argument('--jobs',type=int,default=2)
    args = parser.parse_args()
    root = args.work.resolve()
    if args.design:
        prepare(root,args.planner.resolve(),args.placement.resolve())
    elif args.one:
        execute(root,args.one)
    else:
        def start(name):
            dest = root/'runs'/('s1024-page-'+name)
            if accepted(dest):
                return 0
            require(not dest.exists() and shutil.disk_usage(root).free>(12+args.jobs*5)*2**30,
                    'Partial run or insufficient headroom')
            with (root/'logs'/(name+'.log')).open('x') as log:
                print('Start',name,flush=True)
                rc = subprocess.call([sys.executable,str(Path(__file__).resolve()),str(root),'--one',name],
                                     cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
                print('End',name,rc,flush=True)
                return rc
        with ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(start,read(root/'design.json')['cases']))
        raise SystemExit(any(results))
