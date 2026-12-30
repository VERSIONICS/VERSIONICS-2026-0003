"""Validated local CLI. Optional live adapters are available only through the API."""
import argparse
import csv
import json
import os
import shutil
import sys
from dataclasses import fields
from pathlib import Path
from . import __version__
from .synth import Asset,Reading,Fleet,BIAS_CONDITIONS,generate_fleet
from .validation import ContractError,load_json,validate_fleet,digest,canonical_json,fail
from .pipeline import run_pipeline,score_run,PIPELINES


def write_json(path,value):
    from .outputs import atomic_write_text
    # Serialize before opening any output, including the temporary file.
    atomic_write_text(path,json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+'\n')


def _write_fleet(fleet,path):
    validate_fleet(fleet);write_json(path,fleet.as_dict())


def _read_fleet(path):
    d=load_json(path)
    try:
        if not isinstance(d,dict):fail('fleet','expected object')
        d=dict(d);assets=[]
        for entry in d.pop('assets'):
            a=dict(entry);a['readings']=[Reading(**r) for r in a.get('readings',[])]
            assets.append(Asset(**a))
        if 'decision_cycle' not in d:fail('fleet.decision_cycle','required')
        # Legacy labeled files must explicitly migrate missing B4 evaluation costs.
        if 'policy_cost_ratio' not in d:d['policy_cost_ratio']=d.get('cost_ratio')
        fleet=Fleet(assets=assets,**d)
        validate_fleet(fleet);return fleet
    except (TypeError,KeyError,AttributeError,ValueError) as exc:
        raise ContractError(f'{path}: not a fleet file satisfying schema 1.2: {exc}') from None


def _read_fixtures(path):
    value=load_json(path)
    if not isinstance(value,dict):fail('fixtures','expected object keyed by asset ID')
    return value


def _rows_to_csv(rows,path,fields=None):
    rows=list(rows)
    if not rows:fail('csv','cannot write an empty table')
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    with open(path,'w',newline='',encoding='utf-8') as fh:
        writer=csv.DictWriter(fh,fieldnames=fields or list(rows[0]))
        writer.writeheader()
        for r in rows:writer.writerow({k:r.get(k) for k in writer.fieldnames})


from .run_io import save_run,verify_run

def cmd_verify(a):
    print(json.dumps(verify_run(a.directory),indent=2));return 0


def cmd_generate(a):
    if Path(a.out).exists() and not a.overwrite:fail('out','file exists; use --overwrite to replace it')
    if Path(a.out).is_symlink():fail('out','symlink destination is prohibited')
    f=generate_fleet(a.assets,a.cycles,a.fleet_seed,a.bias,a.cost_ratio,a.split)
    _write_fleet(f,a.out)
    print(f'pdmguard {__version__}: {len(f.assets)} assets written to {a.out}');return 0


def cmd_run(a):
    from .outputs import require_empty_destination
    if a.adapter=='replay' and not a.fixtures:fail('replay','--adapter replay needs --fixtures FILE')
    if a.adapter!='replay' and a.fixtures:fail('fixtures','--fixtures only applies to replay')
    require_empty_destination(a.out)
    f=_read_fleet(a.fleet);fixtures=None
    if a.adapter=='replay':
        if not a.fixtures:fail('replay','--adapter replay needs --fixtures FILE')
        fixtures=_read_fixtures(a.fixtures)
    elif a.fixtures:fail('fixtures','--fixtures only applies to replay')
    params=dict(pipeline=a.pipeline,adapter=a.adapter,samples=a.samples,seed=a.narrative_seed,
                window=a.window,abstain_below=a.abstain_below)
    records=run_pipeline(f,fixtures=fixtures,**params)
    s=score_run(records,f,a.pipeline) if f.cost_ratio is not None and all(type(x.needs_maintenance) is bool for x in f.assets) else None
    save_run(f,records,a.out,params,fixtures,s)
    print(f'pdmguard {__version__}: {a.pipeline} / {a.adapter}; {len(records)} decisions; CHR input = {s.chr if s else "unavailable"}')
    return 0


def cmd_bench(a):
    from .benchmark import run_benchmark
    seeds=[int(v) for v in a.fleet_seeds.split(',')]
    result=run_benchmark(a.out,seeds=seeds,n_assets=a.assets,narrative_seed=a.narrative_seed,
        progress=lambda event: print(json.dumps(dict(status='running',**event)),file=sys.stderr,flush=True))
    print(f'pdmguard {__version__}: {len(result)} rows written to {a.out}');return 0


def cmd_sweep(a):
    from .outputs import atomic_directory
    from .run_io import file_hash,EVALUATION_KEYS
    with atomic_directory(a.out) as staging:
        f=_read_fleet(a.fleet);rows=[]
        thresholds=[i*.05 for i in range(21)]
        for threshold in thresholds:
            records=run_pipeline(f,samples=a.samples,seed=a.narrative_seed,abstain_below=threshold)
            s=score_run(records,f,'P4V2').as_dict()
            rows.append(dict(abstain_below=threshold,**s))
        _rows_to_csv(rows,staging/'coverage_risk.csv')
        write_json(staging/'coverage_risk.json',rows)
        write_json(staging/'input_snapshot.json',f.as_dict())
        execution=dict(records[0]['trace']['execution']);execution.pop('abstain_below')
        config={'profile':'standard-21','execution':execution,'abstain_below':thresholds,
                'evaluation':{key:s[key] for key in EVALUATION_KEYS}}
        write_json(staging/'config.json',config)
        from .artifacts import producer_identity
        manifest={**producer_identity(__file__),'schema_version':'1.9','software_version':__version__,'status':'complete',
                  'n_rows':len(rows),'input_sha256':digest(f.as_dict()),
                  'configuration_sha256':digest(config),
                  'files':{p.name:file_hash(p) for p in sorted(staging.iterdir())}}
        manifest['manifest_sha256']=digest(manifest)
        write_json(staging/'sweep_manifest.json',manifest)
    return 0


def cmd_examples(a):
    src=Path(__file__).parent/'examples';dst=Path(a.extract)/'examples';dst.mkdir(parents=True,exist_ok=True)
    files=[p for p in src.glob('*.py') if not p.name.startswith('__')]
    if any((dst/p.name).is_symlink() for p in files):fail('examples','symlink target is prohibited')
    if not a.overwrite and any((dst/p.name).exists() for p in files):fail('examples','files exist; use --overwrite to replace them')
    count=0
    for p in files:
        if p.name.startswith('__'):continue
        from .outputs import atomic_write_text
        atomic_write_text(dst/p.name,p.read_text(encoding='utf-8'));count+=1
    print(f'pdmguard {__version__}: extracted {count} examples to {dst}');return 0


def cmd_verify_artifact(a):
    from .artifacts import verify_artifact
    print(json.dumps(verify_artifact(a.directory,a.artifact_kind),indent=2));return 0


def cmd_analyze(a):
    from .analysis import main
    main(['--out',a.out]);return 0


def cmd_research(a):
    from .research import main
    main(['--out',a.out]);return 0

def cmd_verify_research(a):
    from .research_verify import verify_research
    print(json.dumps(verify_research(a.directory),indent=2));return 0

def main(argv=None):
    p=argparse.ArgumentParser(prog='pdmguard',description='Structured evidence and narrative decision research prototype')
    p.add_argument('--version',action='version',version=f'pdmguard {__version__}')
    sub=p.add_subparsers(dest='cmd',required=True)
    g=sub.add_parser('generate');g.add_argument('--assets',type=int,default=120);g.add_argument('--cycles',type=int,default=40)
    g.add_argument('--fleet-seed','--seed',dest='fleet_seed',type=int,default=7)
    g.add_argument('--split',default='demo');g.add_argument('--bias',choices=list(BIAS_CONDITIONS),default='none')
    g.add_argument('--cost-ratio',type=float,default=10.);g.add_argument('-o','--out',default='fleet.json');g.add_argument('--overwrite',action='store_true');g.set_defaults(func=cmd_generate)
    r=sub.add_parser('run');r.add_argument('fleet');r.add_argument('--pipeline',choices=list(PIPELINES),default='P4V2')
    r.add_argument('--adapter',choices=['template','replay'],default='template');r.add_argument('--fixtures')
    r.add_argument('--samples',type=int,default=3);r.add_argument('--narrative-seed','--seed',dest='narrative_seed',type=int,default=0)
    r.add_argument('--window',type=int,default=12);r.add_argument('--abstain-below',type=float,default=.72)
    r.add_argument('-o','--out',default='report');r.set_defaults(func=cmd_run)
    b=sub.add_parser('bench');b.add_argument('--assets',type=int,default=120)
    b.add_argument('--fleet-seeds',default=','.join(str(i) for i in range(2001,2011)))
    b.add_argument('--narrative-seed',type=int,default=0);b.add_argument('-o','--out',default='paper_results');b.set_defaults(func=cmd_bench)
    s=sub.add_parser('sweep');s.add_argument('fleet');s.add_argument('--samples',type=int,default=3)
    s.add_argument('--narrative-seed','--seed',dest='narrative_seed',type=int,default=0)
    s.add_argument('-o','--out',default='sweep');s.set_defaults(func=cmd_sweep)
    e=sub.add_parser('examples');e.add_argument('--extract',default='.');e.add_argument('--overwrite',action='store_true');e.set_defaults(func=cmd_examples)
    v=sub.add_parser('verify-run');v.add_argument('directory');v.set_defaults(func=cmd_verify)
    for kind in ('benchmark','sweep','analysis'):
        q=sub.add_parser('verify-'+kind);q.add_argument('directory')
        q.set_defaults(func=cmd_verify_artifact,artifact_kind=kind)
    a=sub.add_parser('analyze');a.add_argument('-o','--out',default='policy_sensitivity');a.set_defaults(func=cmd_analyze)
    q=sub.add_parser('research');q.add_argument('--out',default='research_results');q.set_defaults(func=cmd_research)
    q=sub.add_parser('verify-research');q.add_argument('directory');q.set_defaults(func=cmd_verify_research)
    args=p.parse_args(argv)
    try:return args.func(args)
    except KeyboardInterrupt:
        if args.cmd=='generate':
            message='cancelled: uncommitted temporary file removed; a previous file is preserved unless replacement already completed'
        elif args.cmd=='examples':
            message='cancelled: each file is replaced atomically; earlier completed copies may remain'
        elif args.cmd in ('run','bench','sweep','analyze'):
            message='cancelled: incomplete staging output removed; a target may exist only if publication already completed'
        else:message='cancelled: verification did not complete; input files were not modified'
        print(message,file=sys.stderr);return 130
    except (ValueError,OSError) as exc:
        print(f'error: {exc}',file=sys.stderr);return 2

if __name__=='__main__':raise SystemExit(main())
