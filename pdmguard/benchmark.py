"""Shared experiment harness for CLI and manuscript reproduction."""
import itertools
import random
import statistics
from pathlib import Path
from . import __version__
from .synth import generate_fleet, BIAS_CONDITIONS
from .pipeline import run_pipeline,score_run,budget_baseline,PIPELINES,prepare_scoring
from .evidence import ACT_SEVERITY,build_evidence,severity_from_facts
from .validation import digest,integer,number,fail,canonical_json
from .outputs import atomic_directory

PAPER_SEEDS=tuple(range(2001,2011))
METRICS=('cost','dcr','coverage','selective_error','dfr','chr_input','chr_output','pdi',
         'priority_coverage','false_alarms','misses','escalations','escalated_failures','critical_missing_rate')


def interval(values):
    values=[x for x in values if x is not None]
    if not values:return None,None,None,0
    mean=statistics.fmean(values)
    if len(values)==1:return mean,None,None,1
    rng=random.Random(8011)
    boot=sorted(statistics.fmean(rng.choices(values,k=len(values))) for _ in range(2000))
    return mean,boot[49],boot[1949],len(values)


def aggregate(rows,groups):
    if not isinstance(rows,list) or not rows:fail('aggregate.rows','expected nonempty list')
    if not isinstance(groups,(list,tuple)) or not groups or not all(isinstance(k,str) and k for k in groups) or len(set(groups))!=len(groups):
        fail('aggregate.groups','expected unique grouping column names')
    seen=set();grouped={}
    for i,row in enumerate(rows):
        loc=f'aggregate.rows[{i}]'
        if not isinstance(row,dict) or any(k not in row for k in (*groups,'fleet_seed',*METRICS)):
            fail(loc,'missing grouping, fleet_seed or metric fields')
        integer(row['fleet_seed'],loc+'.fleet_seed')
        key=tuple(row[k] for k in groups)
        for field,value in zip(groups,key):
            if value is None or type(value) in (str,bool):continue
            number(value,loc+'.'+field)
        identity=canonical_json(key)
        unit=(identity,row['fleet_seed'])
        if unit in seen:fail(loc,'duplicate fleet_seed within aggregation group')
        seen.add(unit)
        from .metrics import validate_metrics
        validate_metrics(row,loc+' group='+identity)
        grouped.setdefault(identity,(key,[]))[1].append(row)
    out=[]
    for key,selected in sorted(grouped.values(),key=lambda pair:repr(pair[0])):
        selected=sorted(selected,key=lambda row:row['fleet_seed'])
        record=dict(zip(groups,key))
        for metric in METRICS:
            mean,lo,hi,n=interval([r[metric] for r in selected])
            record.update({metric+'_mean':mean,metric+'_ci_low':lo,metric+'_ci_high':hi,metric+'_valid_seeds':n})
        out.append(record)
    return out


def run_benchmark(out,seeds=PAPER_SEEDS,n_assets=120,narrative_seed=0,progress=None):
    # Validate the whole destination before any simulation; commit only after
    # every table, trace and completion manifest has been written successfully.
    with atomic_directory(out) as staging:
        return _run_benchmark(staging,seeds,n_assets,narrative_seed,progress)


def _run_benchmark(out,seeds,n_assets,narrative_seed,progress=None):
    from .cli import write_json,_rows_to_csv,save_run
    integer(n_assets,'n_assets',1);integer(narrative_seed,'narrative_seed')
    seeds=list(seeds)
    if not seeds or len(set(seeds))!=len(seeds):fail('fleet_seeds','nonempty unique seeds required')
    for seed in seeds:integer(seed,'fleet_seed')
    root=Path(out);root.mkdir(parents=True,exist_ok=True)
    dev=generate_fleet(n_assets=300,seed=1001,split='development')
    dev_ids=set(dev.by_id());scores=[(a.needs_maintenance,severity_from_facts(build_evidence(a,decision_cycle=dev.decision_cycle))) for a in dev.assets]
    from .experiment_contracts import benchmark_config
    config=benchmark_config(seeds,n_assets,narrative_seed)
    input_manifest=[];rows=[];sensitivity=[];sweeps=[];overlap=0;paired=[]
    for seed in seeds:
        cache={}
        for bias in BIAS_CONDITIONS:
            f=generate_fleet(n_assets=n_assets,seed=seed,bias=bias,split='test')
            overlap+=len(dev_ids&set(f.by_id()))
            input_manifest.append({'seed':seed,'bias':bias,'sha256':digest(f.as_dict()),'asset_ids':list(f.by_id()),
                                   'failures':sum(a.needs_maintenance for a in f.assets)})
            by_pipe={};prepared={}
            for p in PIPELINES:
                recs=run_pipeline(f,pipeline=p,samples=3,seed=narrative_seed)
                by_pipe[p]=recs
                prepared[p]=prepare_scoring(recs,f)
                score=prepared[p].score(p).as_dict();rows.append(dict(fleet_seed=seed,**score))
            for reference in ('P4','P4V2'):
                budget=sum(r['escalated'] for r in by_pipe[reference])
                for method in ('risk','random'):
                    p=method.upper()+('_V2' if reference=='P4V2' else '')
                    by_pipe[p]=budget_baseline(by_pipe['P6'],budget,method,seed=seed,reference_policy=reference)
                    prepared[p]=prepare_scoring(by_pipe[p],f)
                    rows.append(dict(fleet_seed=seed,**prepared[p].score(p).as_dict()))
            # Difference in intervention effects is always paired within a seed.
            cache[bias]={p:[(r['asset_id'],r['decision'],r['priority'],r['confidence']) for r in recs] for p,recs in by_pipe.items()}
            if bias=='none':
                # Two consequence regimes x review charges x human accuracy x capacity.
                for p in ('P4','P4V2','P5','P6','HUMAN','RISK','RANDOM','RISK_V2','RANDOM_V2'):
                    for ratio,charge,err,capacity in itertools.product((2.,10.),(.25,1.),(0.,.1),(None,24)):
                        s=prepared[p].score(p,evaluation_cost_ratio=ratio,escalation_cost=charge,
                                    human_false_negative_rate=err,human_false_positive_rate=err,
                                    human_capacity=capacity,queue_delay_cost=1. if capacity is not None else 0.)
                        sensitivity.append(dict(fleet_seed=seed,**s.as_dict()))
                if seed==seeds[0]:
                    save_run(f,by_pipe['P4V2'],root/'worked_run',
                             {'pipeline':'P4V2','samples':3,'seed':narrative_seed,'window':12,'abstain_below':.72},score=prepared['P4V2'].score('P4V2'))
            if seed==seeds[0] and bias in ('none','B3'):
                for i in range(21):
                    threshold=i*.05;recs=run_pipeline(f,pipeline='P4V2',seed=narrative_seed,abstain_below=threshold)
                    sweeps.append(dict(fleet_seed=seed,abstain_below=threshold,**score_run(recs,f,'P4V2').as_dict()))
            if progress is not None:progress({'completed':len(input_manifest),'total':len(seeds)*len(BIAS_CONDITIONS),'fleet_seed':seed,'bias':bias})
        for p in PIPELINES:
            paired.append({'seed':seed,'pipeline':p,'B2_decision_record_changes':sum(a!=b for a,b in zip(cache['none'][p],cache['B2'][p]))})
    if overlap:raise RuntimeError('development/test overlap')
    summaries=aggregate(rows,('bias','pipeline'))
    diffs=paired_cost_differences(rows,seeds)
    write_json(root/'config.json',config);write_json(root/'input_manifest.json',input_manifest)
    write_json(root/'development_check.json',{'design_threshold':ACT_SEVERITY,'healthy_max':max(s for y,s in scores if not y),
          'failure_min':min(s for y,s in scores if y),'n_assets':300,'seed':1001,'split':'development','test_id_overlap':overlap,
          'development_observations_hash':digest([a.observations() for a in dev.assets])})
    _rows_to_csv(rows,root/'benchmark.csv');write_json(root/'benchmark.json',rows)
    _rows_to_csv(summaries,root/'summary.csv');write_json(root/'summary.json',summaries)
    _rows_to_csv(diffs,root/'paired_cost_differences.csv');write_json(root/'paired_cost_differences.json',diffs)
    _rows_to_csv(paired,root/'B2_negative_control.csv');write_json(root/'B2_negative_control.json',paired)
    _rows_to_csv(sensitivity,root/'human_sensitivity.csv');write_json(root/'human_sensitivity.json',sensitivity)
    _rows_to_csv(sweeps,root/'coverage_risk.csv');write_json(root/'coverage_risk.json',sweeps)
    write_json(root/'human_sensitivity_summary.json',aggregate(sensitivity,('pipeline','evaluation_cost_ratio','escalation_cost','human_false_negative_rate','human_false_positive_rate','human_capacity','queue_delay_cost')))
    write_json(root/'data_digest.json',{'benchmark_sha256':digest(rows),'summary_sha256':digest(summaries),'paired_differences_sha256':digest(diffs)})
    from .run_io import file_hash
    from .artifacts import producer_identity
    completion={**producer_identity(__file__),'schema_version':'1.9','software_version':__version__,'status':'complete',
                'scope':'core benchmark outputs; subsequent figures and supplemental analyses have separate manifests',
                'n_rows':len(rows),'configuration_sha256':digest(config),
                'files':{p.relative_to(root).as_posix():file_hash(p) for p in sorted(root.rglob('*')) if p.is_file()}}
    completion['manifest_sha256']=digest(completion)
    write_json(root/'benchmark_manifest.json',completion)
    return rows


def paired_cost_differences(rows,seeds):
    diffs=[]
    index={(r['fleet_seed'],r['bias'],r['pipeline']):r for r in rows}
    for bias in BIAS_CONDITIONS:
        for p in list(PIPELINES)+['RISK','RANDOM','RISK_V2','RANDOM_V2']:
            if p=='P4V2':continue
            vals=[index[seed,bias,'P4V2']['cost']-index[seed,bias,p]['cost'] for seed in sorted(seeds)]
            mean,lo,hi,n=interval(vals)
            diffs.append({'bias':bias,'contrast':'P4V2 minus '+p,'cost_difference_mean':mean,
                          'ci_low':lo,'ci_high':hi,'n_seeds':n})
    return diffs
