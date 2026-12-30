"""Contracts for versioned decision records and separate evaluation fleets."""
from .validation import fail,number,integer,string,digest,canonical_json,ContractError
from .evidence import evidence_from_dict,build_evidence


def validate_records(records,fleet=None):
    if not isinstance(records,list) or not records:fail('records','expected nonempty list')
    ids=[];assets=fleet.by_id() if fleet is not None else None
    for i,r in enumerate(records):
        path=f'records[{i}]'
        if not isinstance(r,dict):fail(path,'expected object')
        try:
            aid=r['asset_id'];string(aid,path+'.asset_id');ids.append(aid)
            integer(r['decision_cycle'],path+'.decision_cycle')
            for field in ('escalated','missing_critical'):
                if type(r[field]) is not bool:fail(path+'.'+field,'expected boolean')
            if r['decision'] not in ('act','defer','abstain') or r['escalated']!=(r['decision']=='abstain'):
                fail(path,'invalid or inconsistent decision')
            for field in ('claims','unsupported','retained_claims','residual_unsupported','requested_samples','effective_samples'):
                integer(r[field],path+'.'+field)
            if r['unsupported']>r['claims'] or r['residual_unsupported']>r['retained_claims'] or r['retained_claims']>r['claims']:
                fail(path,'inconsistent claim counts')
            if r['effective_samples']!=r['requested_samples']:fail(path,'sample count mismatch')
            if r['priority'] is not None:number(r['priority'],path+'.priority')
            if r['confidence'] is not None:number(r['confidence'],path+'.confidence',0,1)
            if r['threshold'] is not None:number(r['threshold'],path+'.threshold',low=0)
            if r['policy_cost_ratio'] is not None:number(r['policy_cost_ratio'],path+'.policy_cost_ratio',positive=True)
            string(r['reason'],path+'.reason')
            trace=r['trace'];pack=evidence_from_dict(trace['evidence'])
            if trace['schema_version']!='1.9':fail(path+'.trace','expected decision schema 1.9')
            if pack.asset_id!=aid or pack.evidence_id!=r['evidence_id'] or pack.decision_cycle!=r['decision_cycle']:
                fail(path,'record/evidence identity mismatch')
            ns,vs=trace['narratives'],trace['verifications']
            if len(ns)!=r['effective_samples'] or len(vs)!=len(ns):fail(path,'trace sample count mismatch')
            if sum(v['n_claims'] for v in vs)!=r['claims'] or sum(v['n_unsupported'] for v in vs)!=r['unsupported']:
                fail(path,'trace claim count mismatch')
            for n,v in zip(ns,vs):
                integer(v['n_claims'],path+'.trace.n_claims');integer(v['n_unsupported'],path+'.trace.n_unsupported')
                if v['n_claims']!=len(n['claims']) or len(v['verdicts'])!=v['n_claims']:
                    fail(path,'narrative/verdict count mismatch')
                if any(type(x['supported']) is not bool for x in v['verdicts']):fail(path,'invalid verdict flag')
                if v['n_unsupported']!=sum(not x['supported'] for x in v['verdicts']):fail(path,'verdict count mismatch')
            residual=vs[0]['n_unsupported'] if vs and not trace['config'].get('verification',False) else 0
            if r['residual_unsupported']!=residual:fail(path,'residual claim count mismatch')
            if len(trace['accepted_facts'])!=r['retained_claims']:fail(path,'retained claim count mismatch')
            if assets is not None:
                if aid not in assets or r['decision_cycle']!=fleet.decision_cycle:fail(path,'evaluation observation identity or time differs')
                fresh=build_evidence(assets[aid],decision_cycle=fleet.decision_cycle,**pack.settings)
                if fresh.evidence_id!=pack.evidence_id:fail(path,'evaluation observations differ from decision evidence')
        except (KeyError,TypeError,AttributeError,IndexError) as exc:
            fail(path,'malformed decision record: '+str(exc))
    if len(ids)!=len(set(ids)):fail('records','duplicate asset IDs')
    if assets is not None and set(ids)!=set(assets):fail('records','must cover every asset exactly once')
    try:
        expected=reconstruct_records(records)
        if canonical_json(expected)!=canonical_json(records):
            fail('records','deterministic semantics differ from the saved evidence and narratives')
    except (KeyError,TypeError,AttributeError,IndexError) as exc:
        fail('records','malformed reconstruction contract: '+str(exc))
    return records


def reconstruct_records(records):
    """Rebuild saved narratives and explicitly declared fleet-level transforms."""
    from .evidence import _decode
    from .pipeline import _record_from_narratives,_apply_budget,_apply_threshold
    base=[]
    execution=records[0]['trace']['execution']
    context=records[0]['trace']['inference_context']
    ratio=records[0]['policy_cost_ratio']
    for record in records:
        trace=record['trace']
        if canonical_json(trace['execution'])!=canonical_json(execution):
            fail('records','mixed executions')
        if canonical_json(trace['inference_context'])!=canonical_json(context):
            fail('records','mixed inference contexts')
        if canonical_json(record['policy_cost_ratio'])!=canonical_json(ratio):
            fail('records','mixed inference policy costs')
        pack=evidence_from_dict(trace['evidence'])
        ns=[_decode(n,pack,execution['adapter']) for n in trace['narratives']]
        base.append(_record_from_narratives(pack,ns,execution,record['policy_cost_ratio'],context))
    if any('budget' in r['trace'] for r in records):
        if any('transform' in r['trace'] or 'budget' not in r['trace'] or
               b['trace']['config']!={'baseline':'P6'} for r,b in zip(records,base)):
            fail('budget','requires a uniform transform of original P6 records')
        options={k:records[0]['trace']['budget'][k] for k in ('budget','method','seed','reference_policy')}
        return _apply_budget(base,**options)
    if any('transform' in r['trace'] for r in records):
        if any('transform' not in r['trace'] or b['trace']['config']!={'baseline':'P5'}
               for r,b in zip(records,base)):
            fail('transform','requires a uniform transform of original P5 records')
        first=records[0]['trace']['transform']
        if first['kind']!='fixed_threshold':fail('transform','unsupported kind')
        return _apply_threshold(base,first['threshold'])
    return base
