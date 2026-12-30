"""Inference without evaluation labels; separately scored decisions and traces."""
from __future__ import annotations
import copy
import math
from dataclasses import dataclass,asdict
from .evidence import build_evidence,narrate,severity_from_facts,severity_from_claims,ACT_SEVERITY,ADAPTERS
from .guard import verify_narrative,gate,act_threshold,severity_probability,cost_action
from .synth import without_labels,BIAS_CONDITIONS
from .validation import validate_fleet,number,integer,string,digest,fail

@dataclass(frozen=True)
class PipelineConfig:
    grounding: bool = True
    verification: bool = True
    cost_sensitive: bool = True
    escalation: bool = True

CONFIGS={
 'P1':PipelineConfig(False,False,False,False),
 'P2':PipelineConfig(True,False,False,False),
 'P3':PipelineConfig(True,True,False,False),
 'P4':PipelineConfig(True,True,True,True),
 'P4V2':PipelineConfig(True,True,True,True),
 'A1':PipelineConfig(True,True,True,False),
 'A2':PipelineConfig(True,True,False,True),
}
PIPELINES={
 'P1':'ungrounded narrative recommendation',
 'P2':'grounded narrative recommendation',
 'P3':'verified unique canonical facts; fixed threshold',
 'P4':'legacy majority-v1 authorization; numerical corrections retained',
 'P4V2':'verified facts; support-v2 authorization and stable cost decision',
 'P5':'evidence-only fixed threshold',
 'P6':'evidence-only cost rule',
 'A1':'verified cost rule without selective escalation',
 'A2':'verified fixed threshold with selective escalation',
 'HUMAN':'all cases escalated; modeled human baseline',
}


def kendall_tau(a,b):
    """Standard tau-b; undefined sequences return None, never an invented zero."""
    if len(a)!=len(b):fail('kendall_tau','inputs must have equal lengths')
    for x in list(a)+list(b):number(x,'kendall_tau input')
    conc=disc=ta=tb=0
    for i in range(len(a)):
        for j in range(i+1,len(a)):
            da,db=a[i]-a[j],b[i]-b[j]
            if da==0 and db==0:continue
            if da==0:ta+=1
            elif db==0:tb+=1
            elif (da>0)==(db>0):conc+=1
            else:disc+=1
    den=math.sqrt((conc+disc+ta)*(conc+disc+tb))
    return (conc-disc)/den if den else None


def _execution_config(pipeline='P4V2',adapter='template',samples=3,seed=0,window=12,
                      abstain_below=.72,hallucination_rate=.22,number_error_rate=.10,
                      config=None,min_points=6,max_age=2):
    """Validate the complete deterministic execution contract."""
    if isinstance(config,dict):
        try:config=PipelineConfig(**config)
        except TypeError as exc:fail('config','invalid PipelineConfig fields: '+str(exc))
    integer(samples,'samples',1);integer(seed,'narrative_seed');integer(window,'window',1)
    number(abstain_below,'abstain_below',0,1)
    number(hallucination_rate,'hallucination_rate',0,1);number(number_error_rate,'number_error_rate',0,1)
    integer(min_points,'min_points',2);integer(max_age,'max_age')
    if not isinstance(pipeline,str) or not pipeline.strip():fail('pipeline','expected nonempty string')
    if adapter not in ADAPTERS:fail('adapter',f'unknown adapter {adapter!r}')
    if config is None:
        if pipeline not in PIPELINES:fail('pipeline',f'unknown pipeline {pipeline!r}')
        cfg=CONFIGS.get(pipeline)
    else:
        if not isinstance(config,PipelineConfig) or any(type(x) is not bool for x in asdict(config).values()):
            fail('config','expected boolean PipelineConfig fields')
        cfg=config
        if pipeline in PIPELINES or pipeline in ('RISK','RANDOM','RISK_V2','RANDOM_V2'):
            if pipeline not in CONFIGS or cfg!=CONFIGS[pipeline]:
                fail('pipeline','reserved policy name does not match its preset; use a distinct custom name')
        if cfg.cost_sensitive or cfg.escalation:
            if not cfg.verification:fail('config','cost or escalation needs verification')
    execution={'pipeline':pipeline,'adapter':adapter,'samples':samples,'seed':seed,'window':window,
               'abstain_below':abstain_below,'hallucination_rate':hallucination_rate,
               'number_error_rate':number_error_rate,'config':asdict(config) if config is not None else None,
               'min_points':min_points,'max_age':max_age}
    return execution,cfg


def inference_context(fleet):
    """Condition and provider-visible note captured at inference, not evaluation."""
    return {'bias':fleet.bias,'context_note':fleet.context_note}


def _checked_context(value):
    if not isinstance(value,dict) or set(value)!={'bias','context_note'}:
        fail('inference_context','expected bias and context_note')
    if not isinstance(value['bias'],str) or value['bias'] not in BIAS_CONDITIONS:
        fail('inference_context.bias','unknown condition')
    string(value['context_note'],'inference_context.context_note',False)
    return dict(value)


def _record_from_narratives(pack,narrs,execution,policy_cost_ratio,context):
    """Rebuild every decision field after generation, with no provider call."""
    normalized,cfg=_execution_config(**execution)
    context=_checked_context(context)
    if set(normalized)!=set(execution):fail('execution','incomplete settings')
    if pack.settings!={k:execution[k] for k in ('window','min_points','max_age')}:
        fail('execution','evidence settings differ')
    if policy_cost_ratio is not None:number(policy_cost_ratio,'policy_cost_ratio',positive=True)
    if len(narrs)!=(execution['samples'] if cfg else 0):fail('narratives','sample count differs')
    if any(n.adapter!=execution['adapter'] for n in narrs):fail('narratives','adapter differs')
    from .adapters import validate_metadata
    for sample,n in enumerate(narrs):
        validate_metadata(n.adapter_metadata,evidence=pack.as_dict(),
            context={'note':context['context_note'],'sample':sample,'policy_cost_ratio':policy_cost_ratio})
    pipeline=execution['pipeline'];samples=execution['samples']
    abstain_below=execution['abstain_below'];min_points=execution['min_points']
    idx=severity_from_facts(pack)
    record={'asset_id':pack.asset_id,'evidence_id':pack.evidence_id,
            'decision_cycle':pack.decision_cycle,'decision':None,'confidence':None,
            'priority':idx,'claims':0,'unsupported':0,'retained_claims':0,
            'residual_unsupported':0,'escalated':False,'missing_critical':False,
            'requested_samples':samples if cfg else 0,'effective_samples':0,
            'reason':'','threshold':None,'policy_cost_ratio':policy_cost_ratio,
            'cost_assumption':'symmetric_fallback_r1' if policy_cost_ratio is None else 'stated_policy_cost',
            'trace':{'schema_version':'1.9','execution':execution,'inference_context':context,'evidence':pack.as_dict(),'narratives':[],
                     'verifications':[],'accepted_facts':[],
                     'config':asdict(cfg) if cfg else {'baseline':pipeline}}}
    if cfg is None:
        if pipeline=='HUMAN':record.update(decision='abstain',reason='all-human baseline')
        elif idx is None:record.update(decision='abstain',reason='insufficient evidence: missing critical facts',missing_critical=True)
        elif pipeline=='P5':record.update(decision='act' if idx>ACT_SEVERITY else 'defer',reason='evidence fixed threshold',threshold=ACT_SEVERITY)
        else:
            thr=act_threshold(policy_cost_ratio)
            record.update(decision=cost_action(idx,policy_cost_ratio),reason='evidence cost rule',threshold=thr)
    else:
        results=[verify_narrative(n,pack) for n in narrs]
        primary,res=narrs[0],results[0]
        record['trace']['narratives']=[n.as_dict() for n in narrs]
        record['trace']['verifications']=[r.as_dict() for r in results]
        record.update(claims=sum(r.n_claims for r in results),unsupported=sum(r.n_unsupported for r in results),effective_samples=len(narrs))
        if not cfg.verification:
            # Baselines intentionally retain unverified values and recommendations.
            votes=[n.recommendation for n in narrs]
            decision=max(('act','defer'),key=lambda d:(votes.count(d),d=='act'))
            record.update(decision=decision,confidence=primary.stated_confidence,priority=severity_from_claims(primary.claims),
                          reason='unverified narrative majority',retained_claims=res.n_claims,residual_unsupported=res.n_unsupported)
            record['trace']['accepted_facts']=[asdict(c) for c in primary.claims]
        else:
            g=gate(narrs,results,pack,policy_cost_ratio,abstain_below=abstain_below,
                   min_readings=min_points,cost_sensitive=cfg.cost_sensitive,escalation=cfg.escalation,
                   gate_rule='majority-v1' if pipeline in CONFIGS and pipeline!='P4V2' else 'support-v2')
            record.update(decision=g.decision,confidence=g.confidence,priority=res.decision_severity,
                          reason=g.reason,threshold=g.threshold,retained_claims=len(res.kept),
                          missing_critical=not res.complete)
            record['trace']['gate']=g.as_dict()
            record['trace']['accepted_facts']=[asdict(c) for c in res.kept]
    record['escalated']=record['decision']=='abstain'
    return record


def run_pipeline(fleet,pipeline=None,adapter='template',samples=3,seed=0,window=12,
                 abstain_below=.72,live_fn=None,fixtures=None,hallucination_rate=.22,
                 number_error_rate=.10,config=None,min_points=6,max_age=2):
    validate_fleet(fleet)
    if pipeline is None:pipeline='CUSTOM' if config is not None else 'P4V2'
    execution,cfg=_execution_config(pipeline,adapter,samples,seed,window,abstain_below,
                                    hallucination_rate,number_error_rate,config,min_points,max_age)
    observed=without_labels(fleet)
    # All deterministic evidence failures are discovered before any provider work.
    prepared=[]
    for asset in observed.assets:
        pack=build_evidence(asset,window,observed.decision_cycle,min_points,max_age)
        severity_from_facts(pack)
        prepared.append((asset,pack))
    records=[]
    for asset,pack in prepared:
        narrs=narrate(pack,asset,observed,adapter,seed,samples,hallucination_rate,
                      number_error_rate,live_fn,fixtures,cfg.grounding) if cfg else []
        records.append(_record_from_narratives(pack,narrs,execution,observed.policy_cost_ratio,inference_context(observed)))
    return records


@dataclass
class RunScore:
    values: dict
    def __post_init__(self):
        from .metrics import normalized_score
        self.values=normalized_score(self.values)
    def as_dict(self):return dict(self.values)
    def __getattr__(self,name):
        try:return self.values[name]
        except KeyError:raise AttributeError(name) from None


def budget_policy(budget):
    return budget['method'].upper()+('_V2' if budget.get('reference_policy','P4')=='P4V2' else '')


@dataclass(frozen=True, init=False)
class PreparedEvaluation:
    """Immutable validated sufficient statistics; no references to caller data.

    Create with prepare_scoring. This is a performance contract, not a Python
    sandbox. Mutating the original records cannot mutate this snapshot.
    """
    _payload: str

    def __init__(self, *args, **kwargs):
        raise TypeError('use prepare_scoring(records, fleet)')

    def score(self, pipeline=None, **evaluation):
        import json
        stats=json.loads(self._payload)
        return _score_statistics(stats, pipeline or stats['pipeline'], **evaluation)

    @property
    def identity(self):
        import json
        return dict(json.loads(self._payload)['identity'])


def prepare_scoring(records,fleet):
    from .records import validate_records
    from .validation import canonical_json
    from .run_io import source_hash
    validate_fleet(fleet);validate_records(records,fleet)
    trace=records[0]['trace']
    expected_pipeline=(budget_policy(trace['budget']) if 'budget' in trace
                       else trace['execution']['pipeline'])
    assets=fleet.by_id();ids=[r['asset_id'] for r in records]
    if len(ids)!=len(set(ids)) or set(ids)!=set(assets):fail('records','must cover every asset exactly once')
    if any(type(a.needs_maintenance) is not bool for a in fleet.assets):
        fail('evaluation','ground-truth labels unavailable; inference is valid but scores cannot be computed')
    fa=miss=esc=esc_f=esc_h=0;pred=[];true=[]
    for r in records:
        a=assets[r['asset_id']];d=r['decision']
        if d not in ('act','defer','abstain') or r['escalated']!=(d=='abstain'):fail('records','invalid or inconsistent decision')
        if d=='abstain':
            esc+=1;esc_f+=int(a.needs_maintenance);esc_h+=int(not a.needs_maintenance)
        elif d=='act' and not a.needs_maintenance:fa+=1
        elif d=='defer' and a.needs_maintenance:miss+=1
        if r['priority'] is not None and a.urgency is not None:
            number(r['priority'],'priority');pred.append(r['priority']);true.append(a.urgency)
    stats=dict(identity={'records_sha256':digest(records),'evaluation_fleet_sha256':digest(fleet.as_dict()),
                        'core_source_sha256':source_hash(),'pipeline':expected_pipeline},
        pipeline=expected_pipeline,bias=trace['inference_context']['bias'],
        default_ratio=fleet.cost_ratio,n=len(records),fa=fa,miss=miss,esc=esc,esc_f=esc_f,esc_h=esc_h,
        claims=sum(r['claims'] for r in records),unsup=sum(r['unsupported'] for r in records),
        kept=sum(r['retained_claims'] for r in records),residual=sum(r['residual_unsupported'] for r in records),
        tau=kendall_tau(pred,true),failures=sum(a.needs_maintenance for a in fleet.assets),
        priority_count=len(pred),critical_missing=sum(r['missing_critical'] for r in records))
    result=object.__new__(PreparedEvaluation)
    object.__setattr__(result,'_payload',canonical_json(stats))
    return result


def score_run(records,fleet,pipeline,evaluation_cost_ratio=None,escalation_cost=.25,
              human_false_negative_rate=0.,human_false_positive_rate=0.,
              human_capacity=None,queue_delay_cost=0.):
    string(pipeline,'score.pipeline')
    return prepare_scoring(records,fleet).score(pipeline,
        evaluation_cost_ratio=evaluation_cost_ratio,escalation_cost=escalation_cost,
        human_false_negative_rate=human_false_negative_rate,
        human_false_positive_rate=human_false_positive_rate,
        human_capacity=human_capacity,queue_delay_cost=queue_delay_cost)


def _score_statistics(stats,pipeline,evaluation_cost_ratio=None,escalation_cost=.25,
              human_false_negative_rate=0.,human_false_positive_rate=0.,
              human_capacity=None,queue_delay_cost=0.):
    string(pipeline,'score.pipeline')
    if pipeline!=stats['pipeline']:fail('score.pipeline','must match recorded policy '+repr(stats['pipeline']))
    ratio=stats['default_ratio'] if evaluation_cost_ratio is None else evaluation_cost_ratio
    number(ratio,'evaluation_cost_ratio',positive=True)
    number(escalation_cost,'escalation_cost',low=0)
    number(human_false_negative_rate,'human_false_negative_rate',0,1)
    number(human_false_positive_rate,'human_false_positive_rate',0,1)
    number(queue_delay_cost,'queue_delay_cost',low=0)
    if human_capacity is not None:integer(human_capacity,'human_capacity')
    n,fa,miss,esc,esc_f,esc_h,claims,unsup,kept,residual,tau,failures=(stats[k] for k in
        ('n','fa','miss','esc','esc_f','esc_h','claims','unsup','kept','residual','tau','failures'))
    queued=max(0,esc-human_capacity) if human_capacity is not None else 0
    # Homogeneous evaluation assumptions permit a count-based sum. This is
    # independent of record order and avoids repeatedly discarding small costs.
    cost=math.fsum((fa,miss*ratio,esc*escalation_cost,
                    esc_f*ratio*human_false_negative_rate,
                    esc_h*human_false_positive_rate,queued*queue_delay_cost))
    covered=n-esc
    return RunScore(dict(pipeline=pipeline,bias=stats['bias'],n_assets=n,chr=unsup/claims if claims else None,
          chr_input=unsup/claims if claims else None,chr_output=residual/kept if kept else None,
          dfr=(fa+miss)/n,selective_error=(fa+miss)/covered if covered else None,
          pdi=None if tau is None else 1-tau,priority_coverage=stats['priority_count']/n,
          dcr=cost/n,coverage=covered/n,escalations=esc,cost=cost,oracle_cost=0.,
          false_alarms=fa,misses=miss,escalated_failures=esc_f,escalated_healthy=esc_h,
          n_failures=failures,autonomous_recall=(failures-miss-esc_f)/failures if failures else None,
          critical_missing_rate=stats['critical_missing']/n,
          expected_missed_failures=miss+esc_f*human_false_negative_rate,queued_cases=queued,
          evaluation_cost_ratio=ratio,escalation_cost=escalation_cost,
          human_false_negative_rate=human_false_negative_rate,human_false_positive_rate=human_false_positive_rate,
          human_capacity=human_capacity,queue_delay_cost=queue_delay_cost))


def budget_baseline(records,budget,method='risk',seed=0,reference_policy='P4'):
    """Escalate a matched number of evidence-only decisions, without truth access."""
    from .records import validate_records
    validate_records(records)
    if any(r['trace']['config']!={'baseline':'P6'} or 'budget' in r['trace'] or 'transform' in r['trace'] for r in records):
        fail('budget','requires original P6 records')
    return _apply_budget(records,budget,method,seed,reference_policy)


def _apply_budget(records,budget,method='risk',seed=0,reference_policy='P4'):
    if reference_policy not in ('P4','P4V2'):fail('reference_policy','expected P4 or P4V2')
    integer(budget,'budget');integer(seed,'seed')
    if budget>len(records):fail('budget','exceeds fleet size')
    if method not in ('risk','random'):fail('method','expected risk or random')
    out=copy.deepcopy(records)
    mandatory={r['asset_id'] for r in out if r['escalated']}
    if len(mandatory)>budget:fail('budget','below mandatory missing-evidence escalations')
    candidates=[r for r in out if r['asset_id'] not in mandatory]
    if method=='random':candidates.sort(key=lambda r:digest([seed,r['asset_id']]))
    else:
        from functools import cmp_to_key
        from .guard import compare_probability_distance
        def compare(a,b):
            value=compare_probability_distance(a['priority'],b['priority'],a['policy_cost_ratio'])
            return value or ((a['asset_id']>b['asset_id'])-(a['asset_id']<b['asset_id']))
        candidates.sort(key=cmp_to_key(compare))
    chosen=mandatory|{r['asset_id'] for r in candidates[:budget-len(mandatory)]}
    for r in out:
        r['trace']['budget']={'method':method,'budget':budget,'seed':seed,'reference_policy':reference_policy,
                              'ranking_rule':'probability-distance-v2' if method=='risk' else 'seeded-hash-v1','base_decision':r['decision'],
                              'base_reason':r['reason'],'selected':r['asset_id'] in chosen,
                              'mandatory':r['asset_id'] in mandatory}
        if r['asset_id'] in chosen:
            r.update(decision='abstain',escalated=True,reason=f'{method} matched-budget escalation')
    return out


def fixed_threshold_variant(records,threshold):
    """Explicit P5 sensitivity transform; base records remain reconstructable."""
    from .records import validate_records
    validate_records(records)
    if any(r['trace']['config']!={'baseline':'P5'} or
           'budget' in r['trace'] or 'transform' in r['trace'] for r in records):
        fail('transform','requires original P5 records')
    return _apply_threshold(records,threshold)


def _apply_threshold(records,threshold):
    number(threshold,'severity_threshold',positive=True)
    out=copy.deepcopy(records)
    for parent,r in zip(records,out):
        r['trace']['transform']={'kind':'fixed_threshold','threshold':threshold,
                                 'parent_record_sha256':digest(parent)}
        if r['priority'] is not None:
            r.update(decision='act' if r['priority']>threshold else 'defer',
                     threshold=threshold,reason='offline fixed-threshold sensitivity',escalated=False)
    return out
