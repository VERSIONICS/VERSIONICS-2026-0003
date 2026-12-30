"""Structured binding, unique-fact verification and heuristic authorization."""
from __future__ import annotations
import math
from dataclasses import dataclass,asdict
from .evidence import Claim, REQUIRED_FACTS, ACT_SEVERITY, severity_from_facts, validate_narrative
from .validation import integer,number,fail,digest,ContractError

NUMERIC_TOLERANCE=.05

@dataclass
class ClaimVerdict:
    claim: str
    supported: bool
    reason: str
    cites: str = ''

@dataclass
class VerificationResult:
    asset_id: str
    verdicts: list
    n_claims: int
    n_unsupported: int
    supported_fraction: float
    kept: list
    regenerated: int
    unique_claims: int
    missing_required: list
    complete: bool
    decision_severity: object
    evidence_id: str
    narrative_id: str
    verified_narrative: dict

    def as_dict(self):return asdict(self)


def _check(c,pack):
    f=pack.by_id().get(c.cites)
    reason='ok'
    if f is None:reason='ungrounded'
    elif c.channel!=f.channel:reason='channel'
    elif c.kind!=f.kind:reason='kind'
    elif c.unit!=f.unit:reason='unit'
    elif abs(c.value-f.value) > (1e-9 if f.value==0 else abs(f.value)*NUMERIC_TOLERANCE):
        reason='directional' if c.value*f.value<0 else 'numeric'
    return ClaimVerdict(c.text,reason=='ok',reason,c.cites)


def _verify_once(n,pack,rounds):
    validate_narrative(n,pack)
    groups={}
    for c in n.claims:groups.setdefault(c.cites,[]).append(c)
    conflicts={fid for fid,cs in groups.items() if len({(c.channel,c.kind,c.unit,c.value) for c in cs})>1}
    verdicts=[ClaimVerdict(c.text,False,'conflicting_duplicate',c.cites) if c.cites in conflicts else _check(c,pack) for c in n.claims]
    valid={c.cites for c,v in zip(n.claims,verdicts) if v.supported}
    # The decision receives canonical fact values, not tolerated narrative values.
    kept=[Claim(f.text,f.channel,f.kind,f.value,f.unit,f.fid) for f in pack.facts if f.fid in valid]
    missing=sorted(set(pack.missing_required)| (set(REQUIRED_FACTS)-valid))
    return VerificationResult(pack.asset_id,verdicts,len(n.claims),sum(not v.supported for v in verdicts),
                              len(valid)/len(groups) if groups else 0.,kept,rounds,len(groups),missing,
                              not missing,severity_from_facts(pack) if not missing else None,pack.evidence_id,
                              digest(n.as_dict()),n.as_dict())


def verify_narrative(narrative,pack,regenerate=None,max_rounds=2):
    integer(max_rounds,'max_rounds')
    current=narrative
    for rounds in range(max_rounds+1):
        result=_verify_once(current,pack,rounds)
        bad=[c for c,v in zip(current.claims,result.verdicts) if not v.supported]
        if not bad or regenerate is None or rounds==max_rounds:return result
        current=regenerate(current,bad,rounds)


def act_threshold(cost_ratio):
    if cost_ratio is None:return .5
    number(cost_ratio,'policy_cost_ratio',positive=True)
    return 1/(1+cost_ratio)


def cost_action(severity, cost_ratio, act_severity=ACT_SEVERITY):
    """Strict logistic cost comparison without rounded probability endpoints.

    Compare S-A+0.35*A*ln(r)>0. A high-precision fallback resolves cancellation
    near the boundary and subnormal scales. The input floats are taken exactly.
    """
    number(severity,'severity');number(act_severity,'act_severity',positive=True)
    ratio=1. if cost_ratio is None else number(cost_ratio,'policy_cost_ratio',positive=True)
    term=.35*act_severity*math.log(ratio)
    margin=math.fsum((severity,-act_severity,term))
    bound=8*max(math.ulp(severity),math.ulp(act_severity),math.ulp(term))
    if abs(margin)<=bound or .35*act_severity==0:
        from decimal import Decimal,localcontext
        with localcontext() as ctx:
            ctx.prec=100
            exact=lambda v: Decimal.from_float(v) if isinstance(v,float) else Decimal(v)
            value=exact(severity)-exact(act_severity)+Decimal('.35')*exact(act_severity)*exact(ratio).ln()
            return 'act' if value>0 else 'defer'
    return 'act' if margin>0 else 'defer'


def severity_probability(severity,act_severity=ACT_SEVERITY):
    """An explicitly uncalibrated logistic score, never a reliability guarantee."""
    number(severity,'severity');number(act_severity,'act_severity',positive=True)
    scale=.35*act_severity
    if act_severity < 1e-300:
        from decimal import Decimal, localcontext
        with localcontext() as ctx:
            ctx.prec=100
            margin=float((Decimal.from_float(float(severity))-Decimal.from_float(float(act_severity)))/(Decimal('0.35')*Decimal.from_float(float(act_severity))))
    else:
        margin=(severity-act_severity)/scale
    # Preserve ordinary-range arithmetic, without the former artificial floor.
    # exp(margin) is safe in the negative tail, including -inf after underflow.
    if margin < -30.:
        tail=math.exp(margin)
        return tail/(1+tail)
    return 1/(1+math.exp(-margin))


def compare_probability_distance(left,right,cost_ratio):
    """Order exact input numbers by distance to the logistic cost threshold.

    On one side of the threshold monotonicity avoids probability subtraction.
    Cross-side comparisons use high precision, including the smallest positive
    binary64 ratio. Symmetry at r=1 is handled before any saturated probability.
    An unresolved numerical comparison is refused, never silently called a tie.
    """
    number(left,'risk.left');number(right,'risk.right')
    ratio=1. if cost_ratio is None else number(cost_ratio,'risk.cost_ratio',positive=True)
    if left==right:return 0
    def cmp(a,b):return (a>b)-(a<b)
    from decimal import Decimal,localcontext
    exact=lambda x:Decimal.from_float(x) if isinstance(x,float) else Decimal(x)
    if ratio==1:
        with localcontext() as ctx:
            ctx.prec=500
            return cmp(abs(exact(left)-13),abs(exact(right)-13))
    side_left=cost_action(left,ratio);side_right=cost_action(right,ratio)
    if side_left==side_right:
        return cmp(left,right) if side_left=='act' else cmp(right,left)
    for precision in (400,800):
        with localcontext() as ctx:
            ctx.prec=precision
            threshold=1/(1+exact(ratio))
            def probability(s):
                z=(exact(s)-13)/Decimal('4.55')
                # Far below 10^-4000, outside any resolvable threshold gap in
                # the supported binary64 input domain; same-side order is exact.
                if z>10000:return Decimal(1)
                if z < -10000:return Decimal(0)
                if z>=0:return 1/(1+(-z).exp())
                tail=z.exp();return tail/(1+tail)
            order=cmp(abs(probability(left)-threshold),abs(probability(right)-threshold))
            if order:return order
    fail('risk.distance','cross-side numerical order unresolved; no name-based tie substituted')

@dataclass
class GateDecision:
    asset_id: str
    decision: str
    confidence: float
    threshold: float
    abstain_below: float
    escalated: bool
    reason: str
    policy_cost_ratio: object
    cost_assumption: str
    score: object
    agreement: float
    gate_rule: str
    complete_fraction: float
    abstain_fraction: float
    supporting_samples: int
    comparison_margin: float
    primary_supported_fraction: float
    primary_stated_confidence: float
    candidate_action: object

    def as_dict(self):return asdict(self)


def gate(narratives,results,pack,cost_ratio,severity=None,act_severity=ACT_SEVERITY,
         abstain_below=.72,min_readings=6,cost_sensitive=True,escalation=True,gate_rule='support-v2'):
    number(abstain_below,'abstain_below',0,1);integer(min_readings,'min_readings',1)
    number(act_severity,'act_severity',positive=True)
    if cost_ratio is not None:number(cost_ratio,'policy_cost_ratio',positive=True)
    if type(cost_sensitive) is not bool or type(escalation) is not bool:fail('gate','policy switches must be booleans')
    if gate_rule not in ('majority-v1','support-v2'):fail('gate_rule','unknown authorization rule')
    if not narratives or len(narratives)!=len(results):fail('gate','narratives and results must be nonempty and aligned')
    for n,r in zip(narratives,results):
        validate_narrative(n,pack)
        if not isinstance(r,VerificationResult):fail('gate','expected VerificationResult')
        integer(r.regenerated,'verification.regenerated')
        expected=_verify_once(n,pack,r.regenerated)
        try:
            matches=digest(r.as_dict())==digest(expected.as_dict())
        except (TypeError,ValueError,AttributeError):matches=False
        if not matches:fail('gate','stale or altered verification; verify the current narrative and evidence again')
    res=results[0]
    candidate=(cost_action(res.decision_severity,cost_ratio,act_severity) if cost_sensitive
               else ('act' if res.decision_severity>act_severity else 'defer')) if res.complete else None
    votes=['abstain' if not r.complete else
           (cost_action(r.decision_severity,cost_ratio,act_severity) if cost_sensitive
            else ('act' if r.decision_severity>act_severity else 'defer')) for r in results]
    supporting=sum(v==candidate for v in votes) if candidate is not None else 0
    complete_fraction=sum(r.complete for r in results)/len(results)
    if gate_rule=='majority-v1':
        legacy_votes=['abstain' if not r.complete else ('act' if r.decision_severity>act_severity else 'defer') for r in results]
        agreement=max(legacy_votes.count(x) for x in set(legacy_votes))/len(legacy_votes)
    else:agreement=supporting/len(results)
    conf=res.supported_fraction*(.55+.45*agreement)*(.85+.15*narratives[0].stated_confidence)
    # Critical coverage is a prerequisite, rather than an offset in a confidence sum.
    enough=not pack.missing_required and all(pack.coverage[c]['count']>=min_readings for c in ('vibration_rms','bearing_temp'))
    if not enough or not res.complete:conf=0.
    threshold=act_threshold(cost_ratio) if cost_sensitive else .5
    assumption='symmetric_fallback_r1' if cost_ratio is None else 'stated_policy_cost'
    score=severity_probability(res.decision_severity,act_severity) if res.complete else None
    if not enough or not res.complete:decision,reason='abstain','insufficient evidence: missing critical facts'
    elif escalation and conf<abstain_below:decision,reason='abstain','support score below escalation threshold'
    else:
        decision=candidate
        reason='within authority'
    return GateDecision(pack.asset_id,decision,conf,threshold,abstain_below,decision=='abstain',
                        reason,cost_ratio,assumption,score,agreement,gate_rule,complete_fraction,
                        1-complete_fraction,supporting,conf-abstain_below,
                        res.supported_fraction,narratives[0].stated_confidence,candidate)
