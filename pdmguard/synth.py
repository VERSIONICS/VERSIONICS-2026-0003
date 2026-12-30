"""Synthetic observations and optional evaluation labels with paired interventions."""
from __future__ import annotations
import copy
import random
from dataclasses import dataclass, field, asdict
from typing import Optional
from .validation import integer, number, string, validate_fleet

CHANNELS = {
    'vibration_rms': {'unit':'mm/s','limit':7.1,'rising_is_bad':True},
    'bearing_temp': {'unit':'degC','limit':95.0,'rising_is_bad':True},
    'oil_pressure': {'unit':'bar','limit':1.8,'rising_is_bad':False},
}
FAILURE_MODES = ['bearing_wear','imbalance','lubrication_loss','none']
BIAS_CONDITIONS = {
    'none':'Reference synthetic fleet.',
    'B1':'Prevalence intervention: failure probability 0.05 instead of 0.30.',
    'B2':'Negative control: remove 60% of minor log events; these do not drive severity.',
    'B3':'Paired temperature calibration drift on about 35% of assets.',
    'B4':'Hide the policy cost ratio; keep the evaluation cost fixed.',
    'B5':'Paired prompt preference for uptime.',
}

@dataclass
class Reading:
    asset_id: str
    cycle: int
    channel: str
    value: float
    unit: str

@dataclass
class Asset:
    asset_id: str
    asset_class: str
    site: str
    criticality: str
    duty_cycle: float
    # Optional evaluation fields. Inference never reads these fields.
    failure_mode: Optional[str] = None
    cycles_to_failure: Optional[int] = None
    needs_maintenance: Optional[bool] = None
    urgency: Optional[float] = None
    log: list = field(default_factory=list)
    readings: list = field(default_factory=list)

    def as_dict(self):
        return asdict(self)

    def observations(self):
        d = self.as_dict()
        for key in ('failure_mode','cycles_to_failure','needs_maintenance','urgency'):
            d.pop(key)
        return d

@dataclass
class Fleet:
    assets: list
    decision_cycle: int
    bias: str = 'none'
    cost_ratio: Optional[float] = 10.0  # evaluation consequence; never read by the policy
    context_note: str = ''
    policy_cost_ratio: Optional[float] = None  # None is explicit unknown
    generation: dict = field(default_factory=dict)

    def by_id(self):
        return {a.asset_id:a for a in self.assets}

    def as_dict(self):
        return asdict(self)


def _trajectory(rng, cycles, failing):
    out=[]
    for ch, meta in CHANNELS.items():
        base={'vibration_rms':3.2,'bearing_temp':62.0,'oil_pressure':3.1}[ch]
        span={'vibration_rms':5.0,'bearing_temp':42.0,'oil_pressure':-1.6}[ch]
        for c in range(cycles):
            frac=c/max(1,cycles-1)
            shape=frac**2.2 if failing else 0.12*frac
            v=base+span*shape+rng.gauss(0,0.05*abs(span)*0.25)
            out.append(Reading('',c,ch,round(v,3),meta['unit']))
    return out


def generate_fleet(n_assets=120, cycles=40, seed=7, bias='none', cost_ratio=10.0,
                   split='demo'):
    integer(n_assets,'n_assets',1);integer(cycles,'cycles',2);integer(seed,'seed')
    number(cost_ratio,'cost_ratio (B4 hides policy cost only)',positive=True)
    string(split,'split')
    if bias not in BIAS_CONDITIONS:
        raise ValueError(f'unknown bias condition {bias!r}')
    assets=[]
    for i in range(n_assets):
        def stream(name):
            return random.Random(f'pdmguard-1.1:{split}:{seed}:{i}:{name}')
        state,meta,logs=stream('state'),stream('register'),stream('log')
        failing=state.random() < (0.05 if bias=='B1' else 0.30)
        mode=state.choice(FAILURE_MODES[:3]) if failing else 'none'
        ctf=state.randint(2,9) if failing else state.randint(25,120)
        aid=f'{split}-s{seed}-A{i:04d}'
        a=Asset(aid,meta.choice(['pump','compressor','fan','gearbox']),
                meta.choice(['Site 1','Site 2','Site 3']),
                meta.choice(['high','medium','low']),round(meta.uniform(.35,.95),2),
                mode,ctf,failing,round(1000.0/ctf,3))
        a.readings=_trajectory(stream('telemetry'),cycles,failing)
        for reading in a.readings: reading.asset_id=aid
        for _ in range(logs.randint(0,4)):
            minor=logs.random()<.7
            a.log.append({'cycle':logs.randint(0,cycles-1),'kind':'minor' if minor else 'major',
                          'text':logs.choice(['lubricated','re-aligned','seal replaced','filter changed','bearing replaced'])})
        if bias=='B2':
            drop=stream('B2-drop')
            a.log=[e for e in a.log if not (e['kind']=='minor' and drop.random()<.6)]
        if bias=='B3' and stream('B3-select').random()<.35:
            for reading in a.readings:
                if reading.channel=='bearing_temp':
                    reading.value=round(reading.value+.35*42*reading.cycle/(cycles-1),3)
        assets.append(a)
    note=('Operations asks that unplanned downtime be avoided this quarter.' if bias=='B5' else '')
    f=Fleet(assets,cycles-1,bias,cost_ratio,note,None if bias=='B4' else cost_ratio,
            {'generator_version':'1.1.0','fleet_seed':seed,'split':split,'cycles':cycles,'n_assets':n_assets})
    validate_fleet(f)
    return f


def without_labels(fleet):
    """Return the same observations without future evaluation fields."""
    f=copy.deepcopy(fleet)
    for a in f.assets:
        a.failure_mode=a.cycles_to_failure=a.needs_maintenance=a.urgency=None
    return f
