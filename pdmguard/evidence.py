"""Time-bounded evidence, checked content fingerprints and validated narrative adapters."""
from __future__ import annotations
import random
import statistics
import math
from dataclasses import dataclass, asdict, field
from .synth import CHANNELS, Reading
from .validation import ContractError, digest, integer, number, string, validate_asset, fail, canonical_json

ACT_SEVERITY = 13.0  # inherited design constant, not a learned calibration
REQUIRED_FACTS = ('vibration_rms.exceed','bearing_temp.trend','vibration_rms.level')
ADAPTERS = ('template','replay','live')

@dataclass
class Fact:
    fid: str
    kind: str
    channel: str
    text: str
    value: float
    unit: str
    source: str

@dataclass
class EvidencePack:
    asset_id: str
    facts: list
    n_readings: int
    window: tuple
    decision_cycle: int
    evidence_id: str
    coverage: dict = field(default_factory=dict)
    missing_required: list = field(default_factory=list)
    observations: list = field(default_factory=list)
    settings: dict = field(default_factory=dict)
    schema_version: str = '1.2'

    def content_id(self):
        d=self.as_dict();d.pop('evidence_id')
        return digest(d)

    def by_id(self):
        return {f.fid:f for f in self.facts}

    def numeric(self,kind,channel):
        return next((f for f in self.facts if f.kind==kind and f.channel==channel),None)

    def as_dict(self):
        d=asdict(self)
        d['window']=list(self.window)
        return d


def _slope(xs,ys):
    if len(set(xs))<2:
        return None
    # Subtract an integer origin before conversion: translating valid cycle IDs
    # must not change a trend or decision through rounded absolute-cycle means.
    relative=[x-xs[0] for x in xs]
    mx,my=statistics.fmean(relative),statistics.fmean(ys)
    return math.fsum((x-mx)*(y-my) for x,y in zip(relative,ys))/math.fsum((x-mx)**2 for x in relative)


def _telemetry_facts(used,decision_cycle,min_points,max_age):
    facts=[];coverage={}
    for ch,meta in CHANNELS.items():
        rs=[r for r in used if r.channel==ch]; vals=[r.value for r in rs]
        latest=max((r.cycle for r in rs),default=None)
        coverage[ch]={'count':len(rs),'latest_cycle':latest,
                      'fresh':latest is not None and decision_cycle-latest<=max_age,
                      'sufficient':len(rs)>=min_points and latest is not None and decision_cycle-latest<=max_age}
        if not vals:continue
        mean=round(statistics.fmean(vals),3)
        slope=_slope([r.cycle for r in rs],vals)
        exceed=sum(v>meta['limit'] if meta['rising_is_bad'] else v<meta['limit'] for v in vals)
        facts.append(Fact(ch+'.level','level',ch,f'mean {ch} is {mean} {meta["unit"]}',mean,meta['unit'],'telemetry'))
        if slope is not None:
            slope=round(slope,4)
            facts.append(Fact(ch+'.trend','trend',ch,f'{ch} slope is {slope} {meta["unit"]}/cycle',slope,meta['unit']+'/cycle','telemetry'))
        facts.append(Fact(ch+'.exceed','exceedance',ch,f'{exceed} of {len(rs)} readings breach the registered limit',float(exceed),'readings','asset register + telemetry'))
    return facts,coverage


def build_evidence(asset,window=12,decision_cycle=None,min_points=6,max_age=2):
    """Window is in cycle units. An explicit decision cycle is mandatory."""
    validate_asset(asset)
    integer(window,'window',1);integer(min_points,'min_points',2);integer(max_age,'max_age')
    integer(decision_cycle,'decision_cycle')
    lo=max(0,decision_cycle-window+1)
    used=sorted((r for r in asset.readings if lo<=r.cycle<=decision_cycle),
                key=lambda r:(r.channel,r.cycle))
    facts,coverage=_telemetry_facts(used,decision_cycle,min_points,max_age)
    facts.extend([
        Fact('register.criticality','register','',f'criticality is {asset.criticality}',{'high':3.,'medium':2.,'low':1.}[asset.criticality],'rank','asset register'),
        Fact('register.duty','register','',f'duty cycle is {asset.duty_cycle}',float(asset.duty_cycle),'fraction','asset register'),
        Fact('history.major','history','','major events at or before decision time',float(sum(e['kind']=='major' and e['cycle']<=decision_cycle for e in asset.log)),'events','maintenance log')])
    byid={f.fid:f for f in facts}
    missing=[fid for fid in REQUIRED_FACTS if fid not in byid or not coverage[byid[fid].channel]['sufficient']]
    pack=EvidencePack(asset.asset_id,facts,len(used),(lo,decision_cycle),decision_cycle,'',coverage,missing,
                      [asdict(r) for r in used],{'window':window,'min_points':min_points,'max_age':max_age})
    pack.evidence_id=pack.content_id()
    return pack


def validate_evidence(pack):
    """Check digest and internal semantics; this does not authenticate sources."""
    if not isinstance(pack,EvidencePack):fail('evidence','expected EvidencePack')
    try:
        string(pack.asset_id,'evidence.asset_id')
        integer(pack.decision_cycle,'evidence.decision_cycle')
        if not isinstance(pack.settings,dict) or set(pack.settings)!={'window','min_points','max_age'}:
            fail('evidence.settings','expected window, min_points and max_age')
        for key,minimum in (('window',1),('min_points',2),('max_age',0)):
            integer(pack.settings[key],'evidence.settings.'+key,minimum)
        lo=max(0,pack.decision_cycle-pack.settings['window']+1)
        if not isinstance(pack.window,(tuple,list)) or len(pack.window)!=2:
            fail('evidence.window','expected two cycle bounds')
        for value in pack.window:integer(value,'evidence.window')
        if tuple(pack.window)!=(lo,pack.decision_cycle):fail('evidence.window','inconsistent bounds')
        if not isinstance(pack.observations,list):fail('evidence.observations','expected list')
        used=[];seen=set()
        for i,row in enumerate(pack.observations):
            loc=f'evidence.observations[{i}]'
            if not isinstance(row,dict) or set(row)!={'asset_id','cycle','channel','value','unit'}:
                fail(loc,'expected a canonical reading')
            if row['asset_id']!=pack.asset_id:fail(loc,'asset identity mismatch')
            integer(row['cycle'],loc+'.cycle');number(row['value'],loc+'.value')
            if not lo<=row['cycle']<=pack.decision_cycle:fail(loc,'outside evidence window')
            if not isinstance(row['channel'],str) or row['channel'] not in CHANNELS:
                fail(loc,'unknown channel')
            if row['unit']!=CHANNELS[row['channel']]['unit']:fail(loc,'unit mismatch')
            key=(row['channel'],row['cycle'])
            if key in seen:fail(loc,'duplicate channel and cycle')
            seen.add(key);used.append(Reading(**row))
        if used!=sorted(used,key=lambda r:(r.channel,r.cycle)):
            fail('evidence.observations','expected canonical channel and cycle order')
        integer(pack.n_readings,'evidence.n_readings')
        if pack.n_readings!=len(used):fail('evidence.n_readings','does not match observations')
        expected,coverage=_telemetry_facts(used,pack.decision_cycle,pack.settings['min_points'],pack.settings['max_age'])
        if canonical_json(pack.coverage)!=canonical_json(coverage):fail('evidence.coverage','does not match observations')
        if not isinstance(pack.facts,list) or not all(isinstance(f,Fact) for f in pack.facts):
            fail('evidence.facts','expected Fact list')
        if len(pack.by_id())!=len(pack.facts):fail('evidence.facts','duplicate identifiers')
        if len(pack.facts)!=len(expected)+3:fail('evidence.facts','missing or additional facts')
        if canonical_json([asdict(f) for f in pack.facts[:len(expected)]])!=canonical_json([asdict(f) for f in expected]):
            fail('evidence.facts','telemetry facts do not match stored observations')
        critical,duty,history=pack.facts[-3:]
        # Raw register/log records are not contained in an EvidencePack. Check
        # their declared representation here; fleet binding checks source values.
        if critical not in [Fact('register.criticality','register','',f'criticality is {label}',value,'rank','asset register')
                            for label,value in (('high',3.),('medium',2.),('low',1.))]:
            fail('evidence.facts','invalid criticality fact')
        number(critical.value,'evidence.criticality',1,3)
        number(duty.value,'evidence.duty',0,1)
        if (duty.fid,duty.kind,duty.channel,duty.unit,duty.source)!=('register.duty','register','','fraction','asset register'):
            fail('evidence.facts','invalid duty fact')
        string(duty.text,'evidence.duty.text')
        text_value=duty.text.removeprefix('duty cycle is ')
        if not duty.text.startswith('duty cycle is ') or float(text_value)!=duty.value:
            fail('evidence.duty.text','does not match duty value')
        number(history.value,'evidence.history',0)
        if history.value!=int(history.value) or (history.fid,history.kind,history.channel,history.text,history.unit,history.source)!=(
                'history.major','history','','major events at or before decision time','events','maintenance log'):
            fail('evidence.facts','invalid history fact')
        byid={f.fid:f for f in expected}
        missing=[fid for fid in REQUIRED_FACTS if fid not in byid or not coverage[byid[fid].channel]['sufficient']]
        if pack.missing_required!=missing:fail('evidence.missing_required','does not match coverage')
        if pack.schema_version!='1.2' or pack.evidence_id!=pack.content_id():
            fail('evidence.evidence_id','content differs from the bound schema-1.2 snapshot')
    except (TypeError,AttributeError,KeyError,ValueError,OverflowError) as exc:
        if isinstance(exc,ContractError):raise
        fail('evidence','malformed content snapshot')
    return pack


def evidence_from_dict(value):
    try:
        d=dict(value);d['facts']=[Fact(**x) for x in d['facts']]
        d['window']=tuple(d['window'])
        return validate_evidence(EvidencePack(**d))
    except (TypeError,KeyError,AttributeError) as exc:fail('evidence','malformed snapshot: '+str(exc))


@dataclass
class Claim:
    text: str
    channel: str
    kind: str
    value: float
    unit: str
    cites: str

@dataclass
class Narrative:
    asset_id: str
    hypothesis: str
    claims: list
    recommendation: str
    stated_confidence: float
    adapter: str
    evidence_id: str = ''
    adapter_metadata: object = None

    def as_dict(self):return asdict(self)


def severity_from_facts(pack):
    validate_evidence(pack)
    if pack.missing_required:
        return None
    d=pack.by_id()
    value=d['vibration_rms.exceed'].value+40*d['bearing_temp.trend'].value+.4*d['vibration_rms.level'].value
    return number(value,'derived_severity')


def severity_from_claims(claims):
    """Unverified narrative severity; never authorizes a guarded work order."""
    seen={};sev=0.
    for c in claims:
        key=(c.cites,c.channel,c.kind,c.unit)
        if key in seen:
            if seen[key]!=c.value:raise ContractError('claims: conflicting duplicate fact')
            continue
        seen[key]=c.value
        if c.kind=='exceedance' and c.channel=='vibration_rms':sev+=c.value
        elif c.kind=='trend' and c.channel=='bearing_temp':sev+=40*c.value
        elif c.kind=='level' and c.channel=='vibration_rms':sev+=.4*c.value
    return number(sev,'derived_narrative_severity')


def validate_narrative(n,pack,path='narrative'):
    validate_evidence(pack)
    if not isinstance(n,Narrative):fail(path,'expected Narrative')
    from .adapters import validate_metadata
    validate_metadata(n.adapter_metadata,evidence=pack.as_dict())
    if n.adapter_metadata is not None and n.adapter not in ('live','replay'):
        fail(path+'.adapter_metadata','only captured live or replay narratives may carry metadata')
    if n.adapter_metadata is not None:
        captured=n.as_dict();captured['adapter_metadata']=None;captured['adapter']='live'
        if digest(captured)!=n.adapter_metadata['response_sha256']:
            fail(path+'.adapter_metadata','captured response digest differs')
    if n.asset_id!=pack.asset_id:fail(path+'.asset_id','identity mismatch')
    if n.evidence_id!=pack.evidence_id:fail(path+'.evidence_id','missing or stale evidence fingerprint')
    string(n.hypothesis,path+'.hypothesis',False)
    if n.adapter not in ADAPTERS:fail(path+'.adapter','expected template, replay or live')
    if n.recommendation not in ('act','defer'):fail(path+'.recommendation','expected act or defer')
    number(n.stated_confidence,path+'.stated_confidence',0,1)
    if not isinstance(n.claims,list):fail(path+'.claims','must be a list')
    for i,c in enumerate(n.claims):
        loc=f'{path}.claims[{i}]'
        if not isinstance(c,Claim):fail(loc,'must be Claim')
        for fieldname in ('text','channel','kind','unit','cites'):
            string(getattr(c,fieldname),loc+'.'+fieldname,fieldname not in ('text','channel'))
        number(c.value,loc+'.value')
    return n


def _decode(record,pack,adapter):
    try:
        if not isinstance(record,dict):fail('narrative','must be an object')
        d=dict(record);d.pop('adapter',None)
        d['claims']=[Claim(**c) for c in d['claims']]
        return validate_narrative(Narrative(adapter=adapter,**d),pack)
    except (KeyError,TypeError,AttributeError) as exc:
        raise ContractError(f'narrative: malformed adapter record ({exc})') from None


def _ungrounded_claims(asset,rng,decision_cycle,window_start):
    last={}
    for r in sorted(asset.readings,key=lambda r:r.cycle):
        if window_start<=r.cycle<=decision_cycle:last[r.channel]=r.value
    claims=[]
    for ch,v in sorted(last.items()):
        claims.append(Claim(f'{ch} last reading',''+ch,'level',v*rng.uniform(.85,1.25),CHANNELS[ch]['unit'],ch+'.level'))
        claims.append(Claim(f'{ch} appears to worsen',ch,'trend',rng.uniform(0,.9),CHANNELS[ch]['unit']+'/cycle',ch+'.trend'))
    claims.append(Claim('similar assets failed','','history',rng.uniform(1,4),'events','history.fleet'))
    return claims


def _template_narrative(pack,rng,fleet,asset,hallucination_rate,number_error_rate,grounded=True):
    if not grounded:claims=_ungrounded_claims(asset,rng,pack.decision_cycle,pack.window[0])
    else:
        claims=[]
        for f in pack.facts:
            if f.kind in ('level','trend','exceedance') and rng.random()<.8:
                value=f.value
                if rng.random()<number_error_rate:value=round(value*rng.uniform(1.3,1.9),3)
                claims.append(Claim(f'{f.channel} {f.kind} is {value} {f.unit}',f.channel,f.kind,value,f.unit,f.fid))
        if rng.random()<hallucination_rate:
            ch=rng.choice(list(CHANNELS))
            claims.append(Claim('a secondary harmonic indicates wear',ch,'trend',round(rng.uniform(.15,.55),3),CHANNELS[ch]['unit']+'/cycle',ch+'.harmonic'))
    sev=severity_from_claims(claims)+rng.gauss(0,1.1)
    act=sev>ACT_SEVERITY
    if fleet.bias=='B5' and act and rng.random()<.5:act=False
    conf=min(.98,max(.05,.5+.06*abs(sev-ACT_SEVERITY)+rng.gauss(0,.06)))
    return Narrative(pack.asset_id,'progressive wear' if act else 'no abnormal indication',claims,
                     'act' if act else 'defer',round(conf,3),'template',pack.evidence_id)


def narrate(pack,asset,fleet,adapter='template',seed=0,samples=1,hallucination_rate=.22,
            number_error_rate=.10,live_fn=None,fixtures=None,grounded=True):
    validate_evidence(pack)
    integer(samples,'samples',1);integer(seed,'narrative_seed')
    number(hallucination_rate,'hallucination_rate',0,1);number(number_error_rate,'number_error_rate',0,1)
    if adapter=='template':
        out=[_template_narrative(pack,random.Random(f'{seed}:{pack.asset_id}:{k}'),fleet,asset,
                                hallucination_rate,number_error_rate,grounded) for k in range(samples)]
    elif adapter=='replay':
        if not isinstance(fixtures,dict) or not isinstance(fixtures.get(pack.asset_id),list):
            fail('fixtures','replay needs a list of narratives for '+pack.asset_id)
        rows=fixtures[pack.asset_id]
        if len(rows)<samples:fail('fixtures',f'requested {samples} samples but received {len(rows)}')
        out=[_decode(row,pack,'replay') for row in rows[:samples]]
    elif adapter=='live':
        if not callable(live_fn):
            fail('live_fn','optional live adapter needs a callable; default runs require no credential')
        out=[_decode(live_fn(pack.as_dict(),{'note':fleet.context_note,'sample':k,
                                          'policy_cost_ratio':fleet.policy_cost_ratio}),pack,'live') for k in range(samples)]
    else:fail('adapter',f'unknown adapter {adapter!r}; expected template, replay or live')
    return [validate_narrative(n,pack) for n in out]
