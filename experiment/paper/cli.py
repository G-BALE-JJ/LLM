"""Paper CLI with a sealed S17 smoke and explicit named recipes."""
import argparse
import json

from .baselines import RECIPES, qualification
from .mixed import RECIPES as MIXED_RECIPES
from .registry import Registry
from .runner import GIB, PROFILES, run_campaign


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command',required=True)
    sub.add_parser('list-assets')
    sub.add_parser('verify-assets')
    smoke=sub.add_parser('smoke')
    smoke.add_argument('--shape',default='s17')
    smoke.add_argument('--case',choices=('off','on'),help='Run just one exact frozen S17 case')
    smoke.add_argument('--campaign',default='smoke_s17_20261223')
    smoke.add_argument('--budget-gib',type=float,default=0.98)
    smoke.add_argument('--retry-startup',action='store_true')
    run=sub.add_parser('run')
    run.add_argument('--shape',required=True)
    run.add_argument('--case',choices=(*RECIPES,*MIXED_RECIPES,'prepared-mixed'),required=True)
    run.add_argument('--campaign',required=True)
    run.add_argument('--budget-gib',type=float,default=1)
    run.add_argument('--allow-idealized',action='store_true')
    batch=sub.add_parser('batch')
    batch.add_argument('--campaign',required=True)
    batch.add_argument('--budget-gib',type=float,required=True)
    batch.add_argument('--case',action='append',required=True,metavar='SHAPE:RECIPE[:PROFILE]')
    batch.add_argument('--jobs',type=int,default=1)
    batch.add_argument('--allow-idealized',action='store_true')
    for command in (run,batch):
        command.add_argument('--candidate-lib-dir')
        command.add_argument('--sfu-timing-profile',choices=PROFILES,default='legacy')
    args=parser.parse_args()
    if args.command=='list-assets':
        registry=Registry()
        print(json.dumps(registry.index,indent=2))
        return
    if args.command=='verify-assets':
        print(json.dumps(Registry().verify_all(),indent=2))
        return
    smoke=args.command=='smoke'
    if args.command=='batch':
        try:
            pairs=[tuple(item.split(':')) for item in args.case]
            for pair in pairs:
                if len(pair) not in (2,3):
                    raise ValueError('Expected SHAPE:RECIPE[:PROFILE]')
                if pair[1] not in MIXED_RECIPES:
                    qualification(pair[1],args.allow_idealized)
            if not 1<=args.jobs<=len(pairs):
                raise ValueError('Invalid worker count')
        except (KeyError,ValueError) as exc:
            parser.error(str(exc))
        result=run_campaign(args.campaign,None,pairs,int(args.budget_gib*GIB),
                            jobs=args.jobs,allow_idealized=args.allow_idealized,
                            candidate_lib_dir=args.candidate_lib_dir,sfu_timing_profile=args.sfu_timing_profile)
        print(json.dumps(result,indent=2))
        return
    if smoke and args.case and args.retry_startup:
        parser.error('--case cannot be combined with --retry-startup')
    if not smoke and args.case in RECIPES:
        try:
            qualification(args.case,args.allow_idealized)
        except ValueError as exc:
            parser.error(str(exc))
    cases = [args.case] if args.case else ['off','on']
    result=run_campaign(args.campaign,args.shape,cases,
                        int(args.budget_gib*GIB),smoke=smoke,retry_startup=smoke and args.retry_startup,
                        allow_idealized=not smoke and args.allow_idealized,
                        candidate_lib_dir=None if smoke else args.candidate_lib_dir,
                        sfu_timing_profile='legacy' if smoke else args.sfu_timing_profile)
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
