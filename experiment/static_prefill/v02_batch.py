"""Run only missing L1 cases with exclusive logs and a shared disk guard."""
import argparse
import fcntl
import subprocess
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from v02_l1 import WORK, ROOT, REFERENCE, reserve_space, accepted, SHAPES, require


def launch(work, reference, cases, jobs):
    require(1<=jobs<=6,'Choose 1–6 workers')
    queue=[]
    for key in dict.fromkeys(cases):
        shape,policy=key.split(':')
        require(shape in SHAPES and policy.replace('+','').isalnum(),'Unknown case')
        out=work/'runs'/key.replace(':','-')
        log=work/'logs'/(out.name+'.log')
        if accepted(out):
            continue
        require(not log.exists() and not out.exists(),'Preserve partial execution '+key)
        queue.append((key,log))

    def one(pair):
        key,log=pair
        with (work/'batch.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            running=sum(1 for p in (work/'runs').iterdir() if not (p/'complete.json').exists())
            reserve_space(work,12*(running+jobs))
            stream=log.open('x')
        with stream:
            print('start',key,flush=True)
            code=subprocess.call([sys.executable,str(Path(__file__).with_name('v02_l1.py').resolve()),
                                  key,'--work',str(work),'--reference',str(reference)],
                                 stdout=stream,stderr=subprocess.STDOUT,cwd=ROOT)
        print(key,code,flush=True)
        return code
    with ThreadPoolExecutor(jobs) as pool:
        codes=list(pool.map(one,queue))
    return int(any(codes))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cases',nargs='+')
    parser.add_argument('--jobs',type=int,default=3)
    parser.add_argument('--work',type=Path,default=WORK)
    parser.add_argument('--reference',type=Path,default=REFERENCE)
    args=parser.parse_args()
    sys.exit(launch(args.work.resolve(),args.reference.resolve(),args.cases,args.jobs))
