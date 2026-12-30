import math,unittest
from decimal import Decimal,localcontext
from pdmguard.guard import severity_probability
from pdmguard.experimental import simulate_review_queue
from pdmguard.adapters import AdapterSession,AdapterResult
from pdmguard.validation import ContractError
from pdmguard.evidence import build_evidence
from pdmguard.synth import generate_fleet

class Round10(unittest.TestCase):
    def test_small_threshold(self):
        for t in (5e-324,1e-323,1e-310,1.,13.):
            for x in (t,math.nextafter(t,math.inf),t*2):
                with localcontext() as c:
                    c.prec=100
                    m=(Decimal.from_float(x)-Decimal.from_float(t))/(Decimal('.35')*Decimal.from_float(t))
                    expected=float(1/(1+(-m).exp()))
                self.assertAlmostEqual(severity_probability(x,t),expected,places=14)
    def test_unrepresentable_clock(self):
        with self.assertRaisesRegex(ContractError,'time_resolution'):
            simulate_review_queue([dict(case_id='x',arrival=1e20,service=1.,cancel_at=None)],until=1e20)
    def test_terminal_and_translation(self):
        for cancel in (0.,1.,2.,3.,None):
            q=simulate_review_queue([dict(case_id='x',arrival=0.,service=2.,cancel_at=cancel)],until=2.)
            self.assertEqual(set(q['finished']),{k for k,v in q['states'].items() if v in ('cancelled','resolved')})
        for shift in (0.,1000.):
            q=simulate_review_queue([dict(case_id='x',arrival=shift,service=2.,cancel_at=None)])
            self.assertEqual(q['finished']['x']-q['started']['x'],2.)
        q=simulate_review_queue([dict(case_id='x',arrival=0.,service=5e-324,cancel_at=None)],until=0.)
        self.assertEqual(q['states']['x'],'in_service')
    def test_exact_budget(self):
        s=AdapterSession(lambda e,c:AdapterResult({},billed_cost=.1),max_cost=.8999999999999999,cost_bound_per_call=.1)
        for _ in range(8):
            with self.assertRaises(ContractError):s({}, {})
        with self.assertRaisesRegex(ContractError,'cost_budget'):s({}, {})
        self.assertEqual(s.calls,8)
        self.assertEqual(s.audit_snapshot()['reserved_cost_decimal'],'0.8')
    def test_response_interrupt(self):
        checks=[]
        def cancelled():
            checks.append(1)
            if len(checks)==2:raise KeyboardInterrupt()
            return False
        s=AdapterSession(lambda e,c:AdapterResult({},billed_cost=.1),cancelled=cancelled)
        with self.assertRaises(KeyboardInterrupt):s({}, {})
        row=s.audit_snapshot()['attempts'][0]
        self.assertEqual(row['status'],'interrupted');self.assertEqual(row['billed_cost'],.1)
    def test_provider_interrupt(self):
        def provider(e,c):raise KeyboardInterrupt()
        s=AdapterSession(provider)
        with self.assertRaises(KeyboardInterrupt):s({}, {})
        self.assertEqual(s.audit_snapshot()['attempts'][0]['status'],'interrupted')
        self.assertEqual(s.audit_snapshot()['unknown_billing_attempts'],1)
    def test_known_bound_category(self):
        s=AdapterSession(lambda e,c:AdapterResult({},billed_cost=.2),max_cost=1.,cost_bound_per_call=.1)
        with self.assertRaisesRegex(ContractError,'cost_bound'):s({}, {})
    def test_pre_call_interrupt_has_no_attempt(self):
        def cancel():raise KeyboardInterrupt()
        s=AdapterSession(lambda e,c:None,cancelled=cancel)
        with self.assertRaises(KeyboardInterrupt):s({}, {})
        self.assertEqual(s.calls,0);self.assertEqual(s.audit_snapshot()['attempts'],[])
    def test_decode_interrupt(self):
        from unittest.mock import patch
        s=AdapterSession(lambda e,c:AdapterResult({},billed_cost=.1))
        with patch('pdmguard.evidence.evidence_from_dict',return_value=None),patch('pdmguard.evidence._decode',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):s({}, {})
        self.assertEqual(s.audit_snapshot()['attempts'][0]['status'],'interrupted')
    def test_retry_reserves_each_attempt(self):
        def provider(e,c):raise ConnectionError()
        s=AdapterSession(provider,max_cost=.29999999999999993,cost_bound_per_call=.1,max_retries=3)
        with self.assertRaisesRegex(ContractError,'cost_budget'):s({}, {})
        self.assertEqual(s.calls,2);self.assertEqual(s.audit_snapshot()['unknown_billing_attempts'],2)
    def test_neighbor_budget(self):
        for budget,count in [(math.nextafter(.3,0.),2),(.3,3),(math.nextafter(.3,1.),3)]:
            s=AdapterSession(lambda e,c:AdapterResult({}),max_cost=budget,cost_bound_per_call=.1)
            for _ in range(count):
                with self.assertRaises(ContractError):s({}, {})
            with self.assertRaisesRegex(ContractError,'cost_budget'):s({}, {})
            self.assertEqual(s.calls,count)
