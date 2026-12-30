"""Checksummed experiment containers with separately reported semantic checks."""
import csv
import io
import platform
from pathlib import Path, PurePosixPath
from . import __version__
from .validation import load_json, digest, canonical_json, fail, integer, ContractError
from .run_io import file_hash, source_hash, verify_run
from .metrics import validate_metrics


def producer_identity(script):
    return {'core_source_sha256':source_hash(),
            'producer':{'name':Path(script).name,'sha256':file_hash(script)},
            'environment':{'python':platform.python_version(),
                'implementation':platform.python_implementation(),
                'system':platform.system(),'machine':platform.machine()}}


def _manifest(root,kind):
    name=kind+'_manifest.json';m=load_json(root/name)
    if not isinstance(m,dict) or m.get('status')!='complete' or m.get('schema_version')!='1.9':
        fail(kind,'expected completed schema 1.9 artifact')
    if m.get('manifest_sha256')!=digest({k:v for k,v in m.items() if k!='manifest_sha256'}):fail(kind,'manifest checksum mismatch')
    if m.get('software_version')!=__version__ or m.get('core_source_sha256')!=source_hash():
        fail(kind,'software version or core source identity differs')
    expected_script={'benchmark':'benchmark.py','sweep':'cli.py','analysis':'analysis.py'}[kind]
    if m.get('producer')!={'name':expected_script,'sha256':file_hash(Path(__file__).with_name(expected_script))}:
        fail(kind,'producer identity differs')
    if not isinstance(m.get('environment'),dict) or set(m['environment'])!={'python','implementation','system','machine'}:
        fail(kind,'missing recorded environment identity')
    files=m.get('files')
    if not isinstance(files,dict) or not files:fail(kind,'missing file manifest')
    for rel,sha in files.items():
        path=PurePosixPath(rel)
        if path.is_absolute() or '..' in path.parts or str(path)!=rel or '\\' in rel:
            fail(kind,'unsafe relative manifest path')
        target=root.joinpath(*path.parts)
        if target.is_symlink() or any(p.is_symlink() for p in target.parents if p!=root.parent):
            fail(kind,'symlink in manifest path')
        if not target.is_file() or file_hash(target)!=sha:fail(rel,'file checksum mismatch')
    # The benchmark permits exactly two separately manifested output trees.
    permitted={'figures','policy_sensitivity'} if kind=='benchmark' else set()
    actual=set()
    for p in root.rglob('*'):
        rel=p.relative_to(root)
        if rel.parts[0] in permitted:continue
        if p.is_symlink():fail(str(rel),'unexpected symlink')
        if p.is_file() and rel.as_posix()!=name:actual.add(rel.as_posix())
    if actual!=set(files):fail(kind,'unexpected or missing files')
    config=load_json(root/('analysis_config.json' if kind=='analysis' else 'config.json'))
    if m.get('configuration_sha256')!=digest(config):fail(kind,'configuration checksum mismatch')
    return m,config


def _same(actual,expected,path):
    if canonical_json(actual)==canonical_json(expected):return
    if isinstance(actual,dict) and isinstance(expected,dict) and set(actual)==set(expected):
        for key in sorted(expected):_same(actual[key],expected[key],path+'.'+key)
    elif isinstance(actual,list) and isinstance(expected,list) and len(actual)==len(expected):
        for i,(a,b) in enumerate(zip(actual,expected)):_same(a,b,path+'['+str(i)+']')
    fail(path,'semantic recomputation differs from the producer contract or bound reference')


def _csv(root,name,rows):
    if not isinstance(rows,list) or not rows:fail(name,'expected nonempty raw rows')
    out=io.StringIO(newline='');w=csv.DictWriter(out,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    out.seek(0)
    with (root/name).open(newline='',encoding='utf-8') as fh:actual=list(csv.reader(fh,strict=True))
    if actual!=list(csv.reader(out,strict=True)):fail(name,'CSV cells differ from canonical JSON')


def _scores(rows,path):
    if not isinstance(rows,list) or not rows:fail(path,'expected nonempty list')
    from .metrics import SCORE_FIELDS
    for i,row in enumerate(rows):
        if not isinstance(row,dict) or not SCORE_FIELDS<=row.keys():fail(path,'incomplete raw score')
        validate_metrics({k:row[k] for k in SCORE_FIELDS},f'{path}[{i}]',complete=True)


def _benchmark(root,m,c):
    from .benchmark import aggregate,paired_cost_differences
    from .pipeline import PIPELINES
    from .synth import BIAS_CONDITIONS
    from .experiment_contracts import benchmark_config
    from .run_io import EVALUATION_KEYS
    _same(c,benchmark_config(c['fleet_seeds'],c['n_assets'],c['narrative_seed']),'benchmark config')
    policies=list(PIPELINES)+['RISK','RANDOM','RISK_V2','RANDOM_V2']
    if c['policies']!=policies:fail('config.policies','unexpected policy set')
    seeds=c['fleet_seeds']
    if not seeds or len(seeds)!=len(set(seeds)):fail('fleet_seeds','expected unique seeds')
    for seed in seeds:integer(seed,'fleet_seed')
    rows=load_json(root/'benchmark.json');_scores(rows,'benchmark')
    expected={(s,b,p) for s in seeds for b in BIAS_CONDITIONS for p in policies}
    keys=[(r['fleet_seed'],r['bias'],r['pipeline']) for r in rows]
    if len(keys)!=len(set(keys)) or set(keys)!=expected or len(rows)!=m['n_rows']:fail('benchmark','row identity or count differs')
    if any(r['n_assets']!=c['n_assets'] for r in rows):fail('benchmark','asset count differs')
    evaluation=dict(evaluation_cost_ratio=c['evaluation_cost_ratio'],escalation_cost=c['human_review_cost'],
        human_false_negative_rate=c['human_fn'],human_false_positive_rate=c['human_fp'],human_capacity=None,queue_delay_cost=0.)
    for r in rows:_same({k:r[k] for k in EVALUATION_KEYS},evaluation,'benchmark evaluation')
    from .synth import generate_fleet
    inputs=[]
    for seed in seeds:
        for bias in BIAS_CONDITIONS:
            f=generate_fleet(n_assets=c['n_assets'],seed=seed,bias=bias,split=c['split'])
            inputs.append(dict(seed=seed,bias=bias,sha256=digest(f.as_dict()),asset_ids=list(f.by_id()),
                               failures=sum(a.needs_maintenance for a in f.assets)))
    _same(load_json(root/'input_manifest.json'),inputs,'benchmark inputs')
    failures={(x['seed'],x['bias']):x['failures'] for x in inputs}
    if any(r['n_failures']!=failures[r['fleet_seed'],r['bias']] for r in rows):fail('benchmark','failure count differs from inputs')
    _csv(root,'benchmark.csv',rows)
    summary=aggregate(rows,('bias','pipeline'));_same(load_json(root/'summary.json'),summary,'summary');_csv(root,'summary.csv',summary)
    diffs=paired_cost_differences(rows,seeds)
    _same(load_json(root/'paired_cost_differences.json'),diffs,'paired costs');_csv(root,'paired_cost_differences.csv',diffs)
    sensitivity=load_json(root/'human_sensitivity.json');_scores(sensitivity,'human sensitivity')
    groups=('pipeline','evaluation_cost_ratio','escalation_cost','human_false_negative_rate','human_false_positive_rate','human_capacity','queue_delay_cost')
    import itertools
    expected={(seed,policy,ratio,charge,err,err,cap,1. if cap is not None else 0.)
        for seed in seeds for policy in ('P4','P4V2','P5','P6','HUMAN','RISK','RANDOM','RISK_V2','RANDOM_V2')
        for ratio,charge,err,cap in itertools.product((2.,10.),(.25,1.),(0.,.1),(None,24))}
    keys=[(r['fleet_seed'],*(r[k] for k in groups)) for r in sensitivity]
    if len(keys)!=len(set(keys)) or set(keys)!=expected or any(r['bias']!='none' or r['n_assets']!=c['n_assets'] for r in sensitivity):
        fail('human sensitivity','incomplete or inconsistent evaluation grid')
    from .metrics import SCORE_FIELDS
    invariant=SCORE_FIELDS-set(EVALUATION_KEYS)-{'cost','dcr','expected_missed_failures','queued_cases'}
    reference={(r['fleet_seed'],r['pipeline']):r for r in rows if r['bias']=='none'}
    for r in sensitivity:
        base=reference[r['fleet_seed'],r['pipeline']]
        _same({k:r[k] for k in invariant},{k:base[k] for k in invariant},'human sensitivity fixed inference')
    _same(load_json(root/'human_sensitivity_summary.json'),aggregate(sensitivity,groups),'human summary')
    _csv(root,'human_sensitivity.csv',sensitivity)
    sweep=load_json(root/'coverage_risk.json');_scores(sweep,'coverage risk');_csv(root,'coverage_risk.csv',sweep)
    spec=c['coverage_sweep'];keys=[(r['bias'],r['abstain_below']) for r in sweep]
    if len(keys)!=len(set(keys)) or set(keys)!={(b,t) for b in spec['biases'] for t in spec['abstain_below']}:
        fail('coverage risk','grid identity differs')
    if any(r['pipeline']!=spec['pipeline'] or r['fleet_seed']!=spec['fleet_seed'] for r in sweep):fail('coverage risk','policy or seed differs')
    for r in sweep:
        if r['n_assets']!=c['n_assets'] or r['n_failures']!=failures[r['fleet_seed'],r['bias']]:fail('coverage risk','input counts differ')
        _same({k:r[k] for k in EVALUATION_KEYS},evaluation,'coverage risk evaluation')
    _same(load_json(root/'data_digest.json'),{'benchmark_sha256':digest(rows),'summary_sha256':digest(summary),'paired_differences_sha256':digest(diffs)},'data_digest')
    _csv(root,'B2_negative_control.csv',load_json(root/'B2_negative_control.json'))
    verify_run(root/'worked_run')
    worked=load_json(root/'worked_run/run_manifest.json')
    execution=worked['parameters']
    for key,value in dict(pipeline='P4V2',samples=c['samples'],seed=c['narrative_seed'],window=c['window'],
                          min_points=c['min_points'],max_age=c['max_age'],abstain_below=c['abstain_below'],
                          adapter=c['adapter'],hallucination_rate=c['hallucination_rate'],number_error_rate=c['number_error_rate']).items():
        _same(execution[key],value,'worked run execution.'+key)
    _same(worked['input_sha256'],inputs[0]['sha256'],'worked run input')
    _same(load_json(root/'worked_run/score.json'),{k:reference[seeds[0],'P4V2'][k] for k in SCORE_FIELDS},'worked run score')
    return {'rows':len(rows),'human_rows':len(sensitivity),'sweep_rows':len(sweep),
            'configuration_binding':'fixed profile, evaluation rows, input manifests and worked-run execution checked',
            'sensitivity_invariants':'bound to matching main inference counts and metrics',
            'semantics':'raw score domains, JSON/CSV, summaries and paired cost intervals recomputed; worked run reexecuted',
            'limit':'other inference runs and B2 decision traces are not regenerated by this command'}


def _sweep(root,m,c):
    from .cli import _read_fleet
    from .pipeline import run_pipeline,score_run
    if set(c)!={'profile','execution','abstain_below','evaluation'} or c['profile']!='standard-21':fail('sweep','expected standard-21 profile')
    _same(c['abstain_below'],[i*.05 for i in range(21)],'sweep standard grid')
    execution=c['execution'];integer(execution['samples'],'samples',1);integer(execution['seed'],'seed')
    from .pipeline import run_pipeline
    fleet=_read_fleet(root/'input_snapshot.json')
    # Bind all fixed execution settings to the CLI producer defaults.
    exemplar=run_pipeline(fleet,samples=execution['samples'],seed=execution['seed'])[0]['trace']['execution']
    exemplar.pop('abstain_below')
    _same(execution,exemplar,'sweep standard execution')
    if digest(fleet.as_dict())!=m['input_sha256']:fail('sweep','input snapshot differs')
    from .run_io import EVALUATION_KEYS
    default_score=score_run(run_pipeline(fleet,samples=execution['samples'],seed=execution['seed']),fleet,'P4V2').as_dict()
    _same(c['evaluation'],{k:default_score[k] for k in EVALUATION_KEYS},'sweep standard evaluation')
    rows=load_json(root/'coverage_risk.json');_scores(rows,'sweep')
    expected=[]
    for t in c['abstain_below']:
        records=run_pipeline(fleet,abstain_below=t,**c['execution'])
        expected.append(dict(abstain_below=t,**score_run(records,fleet,c['execution']['pipeline'],**c['evaluation']).as_dict()))
    _same(rows,expected,'sweep');_csv(root,'coverage_risk.csv',rows)
    if len(rows)!=m['n_rows']:fail('sweep','row count differs')
    return {'rows':len(rows),'profile':'standard-21','standard_grid_complete':True,'semantics':'all 21 sweep decisions and scores reexecuted'}


def _analysis(root,m,c):
    from .benchmark import aggregate
    from .experiment_contracts import analysis_config
    _same(c,analysis_config(),'analysis config')
    from .analysis import analysis_inputs
    inputs=analysis_inputs()
    _same(load_json(root/'input_manifest.json'),inputs,'analysis inputs')
    truth={(x['seed'],x['bias'],x['cost_ratio']):x['failures'] for x in inputs['inputs']}
    counts={}
    for raw,summary,groups,count in (
        ('prevalence_cost_grid','prevalence_cost_summary',('bias','pipeline','policy_cost_ratio'),'grid_rows'),
        ('severity_threshold_sweep','severity_threshold_summary',('bias','severity_threshold'),'threshold_rows')):
        rows=load_json(root/(raw+'.json'));_scores(rows,raw);_csv(root,raw+'.csv',rows)
        if len(rows)!=c[count]:fail(raw,'row count differs')
        expected={(s,b,p,r) for s in c['seeds'] for b in ('none','B1') for p in ('P4','P4V2','P5','P6') for r in c['policy_and_evaluation_ratios']} if count=='grid_rows' else {(s,b,t) for s in c['seeds'] for b in ('none','B3') for t in c['severity_thresholds']}
        keys=[(r['fleet_seed'],r['bias'],r['pipeline'],r['policy_cost_ratio']) if count=='grid_rows' else (r['fleet_seed'],r['bias'],r['severity_threshold']) for r in rows]
        if len(keys)!=len(set(keys)) or set(keys)!=expected or any(r['n_assets']!=c['n_assets'] for r in rows):fail(raw,'incomplete or inconsistent experiment grid')
        for r in rows:
            ratio=r['policy_cost_ratio'] if count=='grid_rows' else 10.
            _same(r['n_failures'],truth[r['fleet_seed'],r['bias'],ratio],f"analysis seed {r['fleet_seed']} {r['bias']} n_failures")
            if count=='grid_rows':
                if r['evaluation_cost_ratio']!=r['policy_cost_ratio'] or r['target_prevalence']!=(.05 if r['bias']=='B1' else .3):fail(raw,'ratio or prevalence binding differs')
            elif r['pipeline']!='P5' or r['evaluation_cost_ratio']!=10.:fail(raw,'threshold sweep must evaluate P5 at ratio 10')
            _same({k:r[k] for k in ('escalation_cost','human_false_negative_rate','human_false_positive_rate','human_capacity','queue_delay_cost')},
                  dict(escalation_cost=.25,human_false_negative_rate=0.,human_false_positive_rate=0.,human_capacity=None,queue_delay_cost=0.),raw+' evaluation')
        _same(load_json(root/(summary+'.json')),aggregate(rows,groups),summary);counts[count]=len(rows)
    return dict(counts,configuration_binding='fixed analysis profile, P5 threshold identity, ratios and evaluation fields checked',semantics='raw score domains, JSON/CSV and both summaries recomputed',
                limit='inference is not regenerated by this command')


def verify_artifact(directory,kind):
    if kind not in ('benchmark','sweep','analysis'):fail('kind','unsupported experiment')
    try:
        root=Path(directory);m,c=_manifest(root,kind)
        result={'benchmark':_benchmark,'sweep':_sweep,'analysis':_analysis}[kind](root,m,c)
        return dict(valid=True,kind=kind,hash_integrity='passed',statistical_semantics='passed',
            environment='recorded, not required to match the verifier',
            assurance='content consistency, not authentication or deployment approval',**result)
    except (KeyError,TypeError,AttributeError,IndexError,csv.Error) as exc:
        fail(kind,'malformed experiment artifact: '+str(exc))
