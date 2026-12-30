"""Reproduce the opt-in R9 research diagnostics; no external data or API calls."""
import argparse,bisect,json,math,platform,statistics,sys,time,tracemalloc
from pathlib import Path

from pdmguard import generate_fleet,run_pipeline,score_run,prepare_scoring
from pdmguard.experimental import generate_overlap_fleet,as_of_snapshot,simulate_review_queue
from pdmguard.evidence import build_evidence,severity_from_facts
from pdmguard.guard import severity_probability
from pdmguard.pipeline import budget_baseline,kendall_tau
from pdmguard.benchmark import interval
from pdmguard.cli import write_json,_rows_to_csv
from pdmguard.outputs import atomic_directory
from pdmguard.run_io import save_run,verify_run,source_hash,file_hash
from pdmguard.records import validate_records
from pdmguard.validation import digest


def require(condition,message):
    if not condition:raise ValueError(message)

def stats(values):
    m,lo,hi,n=interval(values);return dict(mean=m,ci_low=lo,ci_high=hi,n_fleets=n)


def phase_profile(root):
    rows=[]
    for n,samples in ((12,1),(12,3),(12,5),(48,3),(120,3)):
        fleet=generate_fleet(n_assets=n,seed=2011);phases={};tracemalloc.start();start=time.perf_counter()
        def timed(name,fn):
            t=time.perf_counter();out=fn();phases[name]=time.perf_counter()-t;return out
        packs=timed('evidence_build',lambda:[build_evidence(a,decision_cycle=fleet.decision_cycle) for a in fleet.assets])
        records=timed('inference_including_evidence',lambda:run_pipeline(fleet,samples=samples))
        timed('record_validation',lambda:validate_records(records,fleet))
        score=timed('score_full_validation',lambda:score_run(records,fleet,'P4V2'))
        prepared=timed('prepare_scoring',lambda:prepare_scoring(records,fleet))
        timed('prepared_score_only',lambda:prepared.score())
        timed('kendall_only',lambda:kendall_tau(list(range(n)),list(reversed(range(n)))))
        out=root/f'profile_run_{n}_{samples}'
        timed('serialization_save_with_validation',lambda:save_run(fleet,records,out,{},score=score))
        timed('verification_reexecution',lambda:verify_run(out))
        elapsed=time.perf_counter()-start;_,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
        rows.append(dict(n_assets=n,samples=samples,elapsed_seconds=elapsed,peak_traced_bytes=peak,
            artifact_bytes=sum(p.stat().st_size for p in out.iterdir() if p.is_file()),**phases))
        print('profile',n,samples,flush=True)
    write_json(root/'performance.json',{'measurements':rows,'repeats':1,'scope':'diagnostic single passes with tracemalloc; sequential nonoverlapping timing intervals with repeated work and validation where named; their sum is bounded by total elapsed time, not a decomposition of one inference',
        'environment':dict(python=platform.python_version(),system=platform.system()),'algorithm':'Kendall tau-b remains O(N^2); no scalability claim'})


def ablation(root):
    rows=[]
    for seed in range(2001,2011):
        fleet=generate_fleet(seed=seed,split='test')
        for samples in (1,3,5):
            start=time.perf_counter();records=run_pipeline(fleet,samples=samples)
            elapsed=time.perf_counter()-start
            p4=score_run(records,fleet,'P4V2').as_dict();budget=sum(r['escalated'] for r in records)
            base=run_pipeline(fleet,'P6');risk=budget_baseline(base,budget,'risk',seed=seed,reference_policy='P4V2')
            rscore=score_run(risk,fleet,'RISK_V2').as_dict()
            gates=[r['trace']['gate'] for r in records]
            eligible=[r['trace']['gate'] for r in records if r['trace']['verifications'][0]['complete']]
            rows.append(dict(seed=seed,samples=samples,narrative_samples=120*samples,external_provider_calls=0,
                inference_seconds=elapsed,primary_complete=len(eligible),
                agreement_equals_complete_fraction=sum(g['agreement']==g['complete_fraction'] for g in eligible),
                cost=p4['cost'],coverage=p4['coverage'],selective_error=p4['selective_error'],review_count=budget,
                matched_risk_cost=rscore['cost']))
    summary=[]
    for samples in (1,3,5):
        selected=[r for r in rows if r['samples']==samples]
        summary.append(dict(samples=samples,**{k:stats([r[k] for r in selected]) for k in ('cost','coverage','review_count','matched_risk_cost','inference_seconds')}))
    write_json(root/'sample_ablation.json',rows);_rows_to_csv(rows,root/'sample_ablation.csv');write_json(root/'sample_ablation_summary.json',summary)


def observations(f):
    result=[]
    for a in f.assets:
        p=build_evidence(a,decision_cycle=f.decision_cycle)
        result.append(dict(asset_id=a.asset_id,label=int(a.needs_maintenance),severity=None if p.missing_required else severity_from_facts(p)))
    return result


def probability_metrics(pairs):
    if not pairs:return dict(n=0,brier=None,log_loss=None,auc=None,reliability=[])
    pos=[p for p,y in pairs if y];neg=[p for p,y in pairs if not y]
    auc=statistics.fmean((a>b)+.5*(a==b) for a in pos for b in neg) if pos and neg else None
    bins=[]
    for i in range(5):
        values=[(p,y) for p,y in pairs if i/5<=p<((i+1)/5) or (i==4 and p==1)]
        bins.append(dict(low=i/5,high=(i+1)/5,n=len(values),mean_prediction=statistics.fmean(p for p,y in values) if values else None,
            event_fraction=statistics.fmean(y for p,y in values) if values else None))
    return dict(n=len(pairs),brier=statistics.fmean((p-y)**2 for p,y in pairs),
        log_loss=statistics.fmean(-math.log(max(1e-15,min(1-1e-15,p)) if y else max(1e-15,min(1-1e-15,1-p))) for p,y in pairs),auc=auc,reliability=bins)


def fit_calibration_bins(observations,edges):
    fitted=[]
    for i in range(len(edges)+1):
        selected=[r for r in observations if r['severity'] is not None and bisect.bisect_right(edges,r['severity'])==i]
        fitted.append(dict(n=len(selected),events=sum(r['label'] for r in selected),probability=(sum(r['label'] for r in selected)+1)/(len(selected)+2)))
    return fitted


def overlap_calibration(root):
    config=dict(generator='2.0.0-experimental',development_seed=3101,calibration_seed=4101,test_seeds=list(range(5101,5111)),
        development_n=240,calibration_n=240,test_n=120,bins=4,smoothing=1.,ratio=10.,missing_rate=.1,stale_rate=.1,noise=.4,overlap=5.,drift=0.,
        policy='CAL_BIN_V1: act iff fitted bin probability > 1/11; missing evidence escalates',
        selection='four quantile bins fixed a priori; edges from development severity only; bin rates fitted on calibration labels only')
    write_json(root/'research_config.json',config)
    kwargs={k:config[k] for k in ('noise','overlap','missing_rate','stale_rate','drift')}
    dev=generate_overlap_fleet(config['development_n'],seed=config['development_seed'],split='development',**kwargs);cal=generate_overlap_fleet(config['calibration_n'],seed=config['calibration_seed'],split='calibration',**kwargs)
    ds=observations(dev);cs=observations(cal);values=sorted(r['severity'] for r in ds if r['severity'] is not None)
    edges=[values[(len(values)*i)//4] for i in (1,2,3)]
    fitted=fit_calibration_bins(cs,edges)
    frozen={'schema_version':'calibration-1','config_sha256':digest(config),'development_sha256':digest(dev.as_dict()),'calibration_sha256':digest(cal.as_dict()),
        'edges':edges,'bins':fitted,'ratio':10.,'policy_id':'CAL_BIN_V1'}
    write_json(root/'frozen_calibration.json',frozen);frozen_hash=file_hash(root/'frozen_calibration.json')
    ids=set(dev.by_id())|set(cal.by_id());require(len(ids)==480,'development/calibration overlap')
    rows=[];probability_rows=[];inputs=[dict(split='development',sha256=digest(dev.as_dict()),asset_ids=list(dev.by_id())),dict(split='calibration',sha256=digest(cal.as_dict()),asset_ids=list(cal.by_id()))]
    all_observations=[]
    for seed in config['test_seeds']:
        f=generate_overlap_fleet(config['test_n'],seed=seed,split='test',**kwargs);require(ids.isdisjoint(f.by_id()),'test overlap');ids.update(f.by_id())
        obs=observations(f);all_observations.extend(dict(seed=seed,**r) for r in obs)
        inputs.append(dict(split='test',seed=seed,sha256=digest(f.as_dict()),asset_ids=list(f.by_id())))
        direct=None;guarded=None
        for p in ('P5','P6','P4','P4V2'):
            records=run_pipeline(f,p);s=score_run(records,f,p).as_dict();rows.append(dict(seed=seed,policy=p,cost=s['cost'],coverage=s['coverage'],selective_error=s['selective_error'],review_count=s['escalations']))
            if p=='P6':direct=records
            if p=='P4V2':guarded=records
        risk=budget_baseline(direct,sum(r['escalated'] for r in guarded),'risk',seed=seed,reference_policy='P4V2');s=score_run(risk,f,'RISK_V2').as_dict()
        rows.append(dict(seed=seed,policy='RISK_V2',cost=s['cost'],coverage=s['coverage'],selective_error=s['selective_error'],review_count=s['escalations']))
        errors=cost=review=0;pairs=[];heuristic=[]
        for r in obs:
            if r['severity'] is None:review+=1;cost+=.25;continue
            p=fitted[bisect.bisect_right(edges,r['severity'])]['probability'];pairs.append((p,r['label']));heuristic.append((severity_probability(r['severity']),r['label']))
            action=p>1/11;errors+=action!=bool(r['label']);cost+=(int(action and not r['label'])+10*int(not action and r['label']))
        rows.append(dict(seed=seed,policy='CAL_BIN_V1',cost=cost,coverage=(120-review)/120,selective_error=errors/(120-review) if review<120 else None,review_count=review))
        probability_rows.append(dict(seed=seed,missing=review,calibrated=probability_metrics(pairs),heuristic=probability_metrics(heuristic)))
        require(file_hash(root/'frozen_calibration.json')==frozen_hash,'frozen model changed')
        print('overlap',seed,flush=True)
    summaries=[]
    for p in ('P5','P6','P4','P4V2','RISK_V2','CAL_BIN_V1'):
        selected=[r for r in rows if r['policy']==p]
        summaries.append(dict(policy=p,**{k:stats([r[k] for r in selected]) for k in ('cost','coverage','review_count')},
            paired_cost_minus_P5=stats([r['cost']-next(x['cost'] for x in rows if x['seed']==r['seed'] and x['policy']=='P5') for r in selected])))
    for name,obj in [('overlap_results',rows),('overlap_summary',summaries),('probability_diagnostics',probability_rows),('split_manifest',inputs),('test_severities',all_observations)]:write_json(root/(name+'.json'),obj)
    write_json(root/'calibration_acceptance.json',dict(disjoint_assets=len(ids),frozen_before_test=True,unchanged_after_test=file_hash(root/'frozen_calibration.json')==frozen_hash,
        frozen_sha256=frozen_hash,external_validation=False,scope='synthetic held-out diagnostic; neither narrative C nor industrial outcomes are calibrated'))
    _rows_to_csv(rows,root/'overlap_results.csv')


def event_diagnostics(root):
    f=generate_overlap_fleet(12,seed=8001,missing_rate=0.,stale_rate=0.);events=[]
    for a in f.assets:
        for r in a.readings:
            events.append(dict(source_id=f'{r.asset_id}:{r.channel}:{r.cycle}',asset_id=r.asset_id,channel=r.channel,
                measurement_cycle=r.cycle,arrival_cycle=r.cycle+(5 if r.channel=='bearing_temp' else 0)))
    snap=as_of_snapshot(f,events,arrival_cutoff=39)
    write_json(root/'arrival_events.json',events);write_json(root/'as_of_snapshot.json',snap.as_dict())
    write_json(root/'as_of_diagnostic.json',dict(before_readings=sum(len(a.readings) for a in f.assets),after_readings=sum(len(a.readings) for a in snap.assets),
        as_of_escalations=sum(r['escalated'] for r in run_pipeline(snap,'P5')),source_unchanged_sha256=digest(f.as_dict())))
    cases=[dict(case_id=f'case-{i:03}',arrival=float(i//3),service=2.+i%3,cancel_at=float(i//3+1) if i%7==0 else None) for i in range(30)]
    write_json(root/'queue_cases.json',cases)
    for cap in (1,2,4):write_json(root/f'queue_capacity_{cap}.json',simulate_review_queue(cases,capacity=cap,until=12.))


def main(argv=None):
    p=argparse.ArgumentParser();p.add_argument('--out',default='research_results');a=p.parse_args(argv)
    with atomic_directory(a.out) as root:
        phase_profile(root);ablation(root);overlap_calibration(root);event_diagnostics(root)
        manifest=dict(status='complete',software_version='1.13.0',core_source_sha256=source_hash(),producer_sha256=file_hash(__file__),
            files={p.relative_to(root).as_posix():file_hash(p) for p in sorted(root.rglob('*')) if p.is_file()})
        manifest['manifest_sha256']=digest(manifest);write_json(root/'research_manifest.json',manifest)

if __name__=='__main__':main()
