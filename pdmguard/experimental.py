"""Opt-in synthetic research contracts; never substituted for generator 1.1.0.

These components model assumptions. They are not measured industrial telemetry
or observed operator outcomes, and do not alter the default pipeline policies.
"""
import copy,heapq,random
from collections import deque
from .synth import generate_fleet,Reading,CHANNELS
from .validation import integer,number,string,fail,validate_fleet,digest


def generate_overlap_fleet(n_assets=120,seed=3001,split='test',*,noise=.4,
                           overlap=5.,missing_rate=.1,stale_rate=.1,drift=0.):
    """Generator 2.0.0-experimental: overlapping state-conditioned trajectories."""
    for k,v in [('noise',noise),('overlap',overlap)]:number(v,k,low=0)
    for k,v in [('missing_rate',missing_rate),('stale_rate',stale_rate)]:number(v,k,low=0,high=1)
    number(drift,'drift');f=generate_fleet(n_assets=n_assets,seed=seed,split='overlap-'+split)
    for a in f.assets:
        rng=random.Random(f'overlap-v2:{seed}:{split}:{a.asset_id}')
        site_offset={'Site 1':-1.5,'Site 2':0.,'Site 3':1.5}[a.site]
        severity=(18. if a.needs_maintenance else 10.)+rng.gauss(0,overlap)+site_offset
        slope=(severity-1.6)/40+drift
        scale=noise*(.5+a.duty_cycle)
        a.readings=[Reading(a.asset_id,c,ch,value,CHANNELS[ch]['unit'])
            for c in range(40) for ch,value in [('vibration_rms',4+rng.gauss(0,scale*.1)),
                ('bearing_temp',60+slope*c+rng.gauss(0,scale)),('oil_pressure',3+rng.gauss(0,scale*.1))]]
        if rng.random()<missing_rate:a.readings=[r for r in a.readings if r.channel!='bearing_temp']
        if rng.random()<stale_rate:a.readings=[r for r in a.readings if r.cycle<36]
    f.generation.update(generator_version='2.0.0-experimental',research_split=split,
        noise=noise,overlap=overlap,missing_rate=missing_rate,stale_rate=stale_rate,drift=drift)
    validate_fleet(f);return f


def as_of_snapshot(fleet,events,*,arrival_cutoff):
    """arrival-1 sidecar: measurement_cycle and arrival_cycle are separate.

    Each original reading must have exactly one sidecar event. The returned
    fleet contains only measurements available by both declared cutoffs.
    """
    validate_fleet(fleet);integer(arrival_cutoff,'arrival_cutoff')
    if not isinstance(events,list):fail('arrival.events','expected list')
    original={(r.asset_id,r.channel,r.cycle):r for a in fleet.assets for r in a.readings};seen=set();allowed=set()
    for e in events:
        if not isinstance(e,dict) or set(e)!={'source_id','asset_id','channel','measurement_cycle','arrival_cycle'}:fail('arrival.event','unexpected fields')
        string(e['source_id'],'arrival.source_id');integer(e['measurement_cycle'],'measurement_cycle');integer(e['arrival_cycle'],'arrival_cycle')
        key=(e['asset_id'],e['channel'],e['measurement_cycle'])
        if key not in original or key in seen:fail('arrival.event','missing original or duplicate measurement')
        seen.add(key)
        if e['arrival_cycle']<e['measurement_cycle']:fail('arrival.event','arrival precedes measurement')
        if e['measurement_cycle']<=fleet.decision_cycle and e['arrival_cycle']<=arrival_cutoff:allowed.add(key)
    if seen!=set(original):fail('arrival.events','sidecar must cover all original readings')
    if len({e['source_id'] for e in events})!=len(events):fail('arrival.source_id','must be unique')
    out=copy.deepcopy(fleet)
    for a in out.assets:a.readings=[r for r in a.readings if (r.asset_id,r.channel,r.cycle) in allowed]
    out.generation['availability']={'schema_version':'arrival-1','arrival_cutoff':arrival_cutoff,
                                    'events_sha256':digest(events),'input_sha256':digest(fleet.as_dict())}
    validate_fleet(out);return out


def simulate_review_queue(cases,*,capacity=1,until=None):
    """queue-1 deterministic FCFS event simulation with cancellable service.

    Equal-time ordering is completion, cancellation, arrival, then dispatch.
    The ledger records conservation at every transition. No human accuracy or
    effectiveness score is inferred from this queue model.
    """
    integer(capacity,'queue.capacity',1)
    if until is not None:number(until,'queue.until',low=0)
    if not isinstance(cases,list):fail('queue.cases','expected list')
    index={};events=[]
    for c in cases:
        if not isinstance(c,dict) or set(c)!={'case_id','arrival','service','cancel_at'}:fail('queue.case','unexpected fields')
        string(c['case_id'],'case_id');cid=c['case_id']
        if cid in index:fail('queue.case_id','duplicate')
        number(c['arrival'],'arrival',low=0);number(c['service'],'service',positive=True)
        if c['cancel_at'] is not None:number(c['cancel_at'],'cancel_at',low=c['arrival'])
        index[cid]=copy.deepcopy(c);heapq.heappush(events,(c['arrival'],2,cid,'arrive'))
        if c['cancel_at'] is not None:heapq.heappush(events,(c['cancel_at'],1,cid,'cancel'))
    states={};waiting=deque();ledger=[];started={};finished={};pending_cancel=set()
    def log(t,cid,event):
        counts={k:sum(v==k for v in states.values()) for k in ('waiting','in_service','resolved','cancelled')}
        if sum(counts.values())!=len(states):fail('queue.conservation','state count differs')
        ledger.append(dict(time=t,case_id=cid,event=event,arrived=len(states),**counts))
    while events:
        t=events[0][0]
        if until is not None and t>until:break
        # Complete all equal-time external events before dispatch.
        while events and events[0][0]==t:
            _,_,cid,event=heapq.heappop(events)
            if event=='arrive':
                states[cid]='cancelled' if cid in pending_cancel else 'waiting'
                if states[cid]=='waiting':waiting.append(cid)
                else:finished[cid]=t
                log(t,cid,'arrival_cancelled' if cid in pending_cancel else 'arrive')
            elif event=='cancel':
                if cid not in states:pending_cancel.add(cid)
                elif states[cid] in ('waiting','in_service'):states[cid]='cancelled';finished[cid]=t;log(t,cid,'cancel')
            elif states.get(cid)=='in_service':states[cid]='resolved';finished[cid]=t;log(t,cid,'resolve')
        while waiting and sum(v=='in_service' for v in states.values())<capacity:
            cid=waiting.popleft()
            if states[cid]!='waiting':continue
            states[cid]='in_service';started[cid]=t;log(t,cid,'start')
            finish=t+index[cid]['service'];number(finish,'queue.completion',low=0)
            if finish<=t:fail('queue.time_resolution','positive service does not advance the float clock')
            heapq.heappush(events,(finish,0,cid,'complete'))
    return {'schema_version':'queue-1','discipline':'FCFS; equal arrivals sorted by case_id',
        'capacity':capacity,'until':until,'input_sha256':digest(cases),'ledger':ledger,
        'states':states,'started':started,'finished':finished,
        'wait_times':{cid:t-index[cid]['arrival'] for cid,t in started.items()}}
