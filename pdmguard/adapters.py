"""Managed, auditable provider boundary. Deadlines require provider cooperation.

No credentials or exception text enter the ledger. A reservation is a budget
limit, not a billed amount. Unknown charges are never reported as zero.
"""
import copy
from decimal import Decimal, localcontext
from fractions import Fraction

def _money_sum(values):
    with localcontext() as ctx:
        ctx.prec=500
        return sum((Decimal(str(v)) for v in values),Decimal(0))
import math
import time
from dataclasses import dataclass
from .validation import fail,integer,number,string,digest,ContractError


@dataclass(frozen=True)
class AdapterResult:
    narrative: dict
    request_id: object = None
    model_id: object = None
    billed_cost: object = None


def _safe_fail(code,message):
    raise ContractError(code+': '+message) from None


class AdapterSession:
    def __init__(self,provider,*,model_id=None,prompt_version=None,max_calls=1000,
                 timeout_seconds=30.,max_retries=0,max_cost=None,cost_bound_per_call=None,
                 max_elapsed_seconds=None,cancelled=None,clock=time.monotonic):
        if not callable(provider):fail('provider','expected callable')
        if not callable(clock):fail('adapter.clock','expected callable')
        integer(max_calls,'max_calls',1);integer(max_retries,'max_retries')
        number(timeout_seconds,'timeout_seconds',positive=True)
        if max_elapsed_seconds is not None:number(max_elapsed_seconds,'max_elapsed_seconds',positive=True)
        for k,v in (('model_id',model_id),('prompt_version',prompt_version)):
            if v is not None:string(v,k)
        if max_cost is not None:
            number(max_cost,'max_cost',low=0);number(cost_bound_per_call,'cost_bound_per_call',positive=True)
        elif cost_bound_per_call is not None:fail('cost_bound_per_call','requires max_cost')
        if cancelled is not None and not callable(cancelled):fail('cancelled','expected callable')
        self.provider=provider;self.model_id=model_id;self.prompt_version=prompt_version
        self.max_calls=max_calls;self.timeout=timeout_seconds;self.max_retries=max_retries
        self.max_cost=max_cost;self.bound=cost_bound_per_call;self.cancelled=cancelled
        self.max_elapsed=max_elapsed_seconds;self.clock=clock;self.started=None
        self._cost_breached=False
        self._clock_failed=False;self._last_clock=None
        self.calls=0;self.reserved_cost=0.;self._reserved=Decimal(0);self._ledger=[]

    def audit_snapshot(self):
        return {'schema_version':'adapter-ledger-1','calls':self.calls,
            'reserved_cost':self.reserved_cost,'cost_breached':self._cost_breached,
            'clock_failed':self._clock_failed,
            'reserved_cost_decimal':str(self._reserved),
            'confirmed_billed_cost_decimal':str(_money_sum(x['billed_cost'] for x in self._ledger if x['billed_cost'] is not None)),
            'confirmed_billed_cost':float(_money_sum(x['billed_cost'] for x in self._ledger if x['billed_cost'] is not None)),
            'unknown_billing_attempts':sum(x['billed_cost'] is None for x in self._ledger),
            'attempts':copy.deepcopy(self._ledger),
            'scope':'local attempts; idempotency and final billing require provider reconciliation'}

    def save_audit(self,path):
        from .cli import write_json
        write_json(path,self.audit_snapshot())

    def _read_clock(self):
        if self._clock_failed:
            _safe_fail('adapter.clock','session stopped after a clock failure; create a new session')
        try:
            value=self.clock()
            number(value,'adapter.clock')
            if self._last_clock is not None and value<self._last_clock:
                raise ValueError('clock regressed')
        except Exception:
            self._clock_failed=True
            _safe_fail('adapter.clock','clock must return finite, nondecreasing numeric readings')
        self._last_clock=value
        return value

    def _check_cancelled(self):
        if self.cancelled is None:return False
        try:
            return bool(self.cancelled())
        except Exception:
            _safe_fail('adapter.cancel_callback','cancellation callback failed; no decision published')

    def _deadline(self,before,timeout):
        deadline=before+timeout
        # A positive budget must advance the representable absolute deadline.
        # Round down if addition would otherwise grant more time than requested.
        if isinstance(deadline,float) and Fraction(deadline)>Fraction(before)+Fraction(timeout):
            deadline=math.nextafter(deadline,-math.inf)
        if not math.isfinite(deadline) or deadline<=before:
            self._clock_failed=True
            _safe_fail('adapter.clock','positive timeout cannot be represented at this clock reading')
        return deadline

    def __call__(self,evidence,context):
        if self._cost_breached:fail('adapter.cost_bound','session stopped after a declared billing bound violation; reconcile externally and create a new session')
        request={'schema_version':'adapter-request-1','evidence_sha256':digest(evidence),
                 'context':copy.deepcopy(context),'requested_model_id':self.model_id,
                 'prompt_version':self.prompt_version}
        request_hash=digest(request);started=self._read_clock()
        if self.started is None:self.started=started
        for attempt in range(self.max_retries+1):
            if self._check_cancelled():fail('adapter.cancelled','request cancelled')
            if self.calls>=self.max_calls:fail('adapter.call_budget','exhausted')
            if self.max_cost is not None and Fraction(self._reserved)+Fraction(str(self.bound))>Fraction(str(self.max_cost)):
                fail('adapter.cost_budget','next worst-case reservation exceeds limit')
            before=self._read_clock();timeout=self.timeout
            if self.max_elapsed is not None:
                timeout=min(timeout,self.max_elapsed-(before-self.started))
                if timeout<=0:fail('adapter.elapsed_budget','session deadline exhausted')
            deadline=self._deadline(before,timeout)
            self.calls+=1
            if self.bound is not None:
                self._reserved=_money_sum((self._reserved,self.bound));self.reserved_cost=float(self._reserved)
            entry={'sequence':self.calls,'request_sha256':request_hash,'attempt':attempt+1,
                   'status':'started','reserved_cost':self.bound,'billed_cost':None,
                   'elapsed_seconds':None,'error_code':None}
            self._ledger.append(entry)
            try:
                result=self.provider(copy.deepcopy(evidence),dict(copy.deepcopy(context),
                    timeout_seconds=timeout,deadline_monotonic=deadline,idempotency_key=request_hash))
                if isinstance(result,AdapterResult) and result.billed_cost is not None:
                    number(result.billed_cost,'adapter.billed_cost',low=0)
                    entry['billed_cost']=result.billed_cost
                    if self.bound is not None and Fraction(str(result.billed_cost))>Fraction(str(self.bound)):
                        self._cost_breached=True
                        entry.update(status='response_rejected',error_code='adapter.cost_bound')
                        _safe_fail('adapter.cost_bound','provider exceeded declared bound; session stopped')
                after=self._read_clock();entry['elapsed_seconds']=after-before
                if after-before>timeout:raise TimeoutError()
            except ContractError:
                if self._cost_breached:raise
                if self._clock_failed:
                    entry.update(status='response_rejected',error_code='adapter.clock')
                    raise
                entry.update(status='provider_failed',error_code='adapter.provider')
                _safe_fail('adapter.provider','provider returned invalid billing')
            except (TimeoutError,ConnectionError):
                entry.update(status='transport_failed',error_code='adapter.transport')
                if attempt<self.max_retries:continue
                _safe_fail('adapter.transport','timeout or connection failure; no decision published')
            except Exception:
                entry.update(status='provider_failed',error_code='adapter.provider')
                _safe_fail('adapter.provider','provider failed; details remain in provider-side logs')
            except BaseException:
                entry.update(status='interrupted',error_code='adapter.interrupted')
                raise
            try:
                if not isinstance(result,AdapterResult) or not isinstance(result.narrative,dict):
                    fail('adapter.format','provider must return AdapterResult containing a narrative object')
                if result.billed_cost is not None:
                    number(result.billed_cost,'adapter.billed_cost',low=0)
                    entry['billed_cost']=result.billed_cost
                    if self.bound is not None and result.billed_cost>self.bound:
                        fail('adapter.cost_bound','provider exceeded declared bound; check external billing')
                if self._check_cancelled():fail('adapter.cancelled','response discarded')
                if 'adapter_metadata' in result.narrative:fail('adapter.format','provider cannot set wrapper metadata')
                from .evidence import _decode,evidence_from_dict
                captured=_decode(result.narrative,evidence_from_dict(evidence),'live').as_dict()
                metadata={'request':request,'requested_model_id':self.model_id,
                    'responded_model_id':result.model_id,'prompt_version':self.prompt_version,
                    'request_id':result.request_id,'request_sha256':request_hash,
                    'response_sha256':digest(captured),'latency_seconds':max(0.,after-started),
                    'attempts':attempt+1,'billed_cost':result.billed_cost,'timeout_seconds':timeout}
                validate_metadata(metadata,evidence=evidence,context=context)
            except BaseException as exc:
                if not isinstance(exc,Exception):
                    entry.update(status='interrupted',error_code='adapter.interrupted')
                    raise
                code=next((c for c in ('adapter.cost_bound','adapter.cancelled','adapter.cancel_callback') if isinstance(exc,ContractError) and str(exc).startswith(c+':')), 'adapter.format')
                entry.update(status='response_rejected',error_code=code)
                # Schema errors can quote provider data; expose only a safe category.
                _safe_fail(code,'response validation failed; no decision published')
            entry.update(status='accepted')
            return dict(captured,adapter_metadata=metadata)


def _sha(v,path):
    if not isinstance(v,str) or len(v)!=64 or any(c not in '0123456789abcdef' for c in v):
        fail(path,'expected SHA-256 hex')


def validate_metadata(value,*,evidence=None,context=None):
    if value is None:return
    fields={'request','requested_model_id','responded_model_id','prompt_version','request_id',
            'request_sha256','response_sha256','latency_seconds','attempts','billed_cost','timeout_seconds'}
    if not isinstance(value,dict) or set(value)!=fields:fail('adapter_metadata','unexpected fields')
    for k in ('requested_model_id','responded_model_id','prompt_version','request_id'):
        if value[k] is not None:string(value[k],'adapter_metadata.'+k)
    for k in ('request_sha256','response_sha256'):_sha(value[k],'adapter_metadata.'+k)
    request=value['request']
    if not isinstance(request,dict) or set(request)!={'schema_version','evidence_sha256','context','requested_model_id','prompt_version'}:
        fail('adapter_metadata.request','unexpected fields')
    if request['schema_version']!='adapter-request-1' or not isinstance(request['context'],dict):fail('adapter_metadata.request','invalid request schema')
    _sha(request['evidence_sha256'],'adapter_metadata.request.evidence_sha256')
    if request['requested_model_id']!=value['requested_model_id'] or request['prompt_version']!=value['prompt_version']:
        fail('adapter_metadata.request','model or prompt binding differs')
    if digest(request)!=value['request_sha256']:fail('adapter_metadata.request_sha256','request binding differs')
    if evidence is not None and digest(evidence)!=request['evidence_sha256']:fail('adapter_metadata.request','evidence binding differs')
    if context is not None and digest(context)!=digest(request['context']):fail('adapter_metadata.request','context binding differs')
    integer(value['attempts'],'adapter_metadata.attempts',1)
    number(value['latency_seconds'],'adapter_metadata.latency_seconds',low=0)
    number(value['timeout_seconds'],'adapter_metadata.timeout_seconds',positive=True)
    if value['billed_cost'] is not None:number(value['billed_cost'],'adapter_metadata.billed_cost',low=0)
