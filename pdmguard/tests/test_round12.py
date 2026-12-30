"""R12 regression cases for anomalous clocks and contradictory timing records."""
import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from pdmguard import ContractError
from pdmguard.adapters import AdapterSession,AdapterResult
from pdmguard.evidence import build_evidence
from pdmguard.tests.test_round8 import simple_fleet
from pdmguard.tests.test_round9 import payload
from pdmguard.performance import validate_performance,PROFILES,PHASES
from pdmguard.synth import generate_fleet

class ClockTests(unittest.TestCase):
    def setUp(self):self.pack=build_evidence(simple_fleet().assets[0],decision_cycle=5).as_dict()
    def session(self,values,**kw):
        self.provider=Mock(side_effect=lambda e,c:AdapterResult(payload(e),billed_cost=.1))
        self.clock=Mock(side_effect=values)
        return AdapterSession(self.provider,clock=self.clock,max_retries=2,max_cost=1.,cost_bound_per_call=.2,**kw)
    def test_noncallable_clock(self):
        with self.assertRaisesRegex(ContractError,'adapter.clock'):AdapterSession(Mock(),clock=None)
    def test_invalid_initial_read_never_calls_provider(self):
        for v in (float('nan'),float('inf'),-float('inf'),True,'0',None,RuntimeError('PRIVATE_CLOCK')):
            with self.subTest(value=v):
                s=self.session([v])
                with self.assertRaisesRegex(ContractError,'adapter.clock'):s(self.pack,{})
                self.assertEqual(s.calls,0);self.provider.assert_not_called()
                self.assertTrue(s.audit_snapshot()['clock_failed'])
    def test_invalid_before_call_does_not_reserve(self):
        for v in (float('nan'),9.,RuntimeError('PRIVATE_CLOCK')):
            with self.subTest(value=v):
                s=self.session([10.,v])
                with self.assertRaisesRegex(ContractError,'adapter.clock'):s(self.pack,{})
                self.assertEqual(s.calls,0);self.assertEqual(s.reserved_cost,0.)
    def test_invalid_after_call_preserves_bill_and_stops_session(self):
        for v in (float('nan'),float('inf'),9.,RuntimeError('PRIVATE_CLOCK')):
            with self.subTest(value=v):
                s=self.session([10.,10.,v])
                for _ in range(2):
                    with self.assertRaisesRegex(ContractError,'adapter.clock'):s(self.pack,{})
                a=s.audit_snapshot();self.assertEqual(self.provider.call_count,1)
                self.assertEqual(a['confirmed_billed_cost'],.1);self.assertEqual(a['reserved_cost'],.2)
                self.assertEqual(a['unknown_billing_attempts'],0)
                self.assertIsNone(a['attempts'][0]['elapsed_seconds'])
                self.assertEqual(a['attempts'][0]['error_code'],'adapter.clock')
                self.assertNotIn('PRIVATE_CLOCK',json.dumps(a))
    def test_equal_ticks_are_valid(self):
        s=self.session([10.,10.,10.],max_elapsed_seconds=1.)
        self.assertEqual(s(self.pack,{})['adapter_metadata']['latency_seconds'],0.)
    def test_clock_regression_between_calls_is_rejected(self):
        s=self.session([10.,10.,11.,10.]);s(self.pack,{})
        with self.assertRaisesRegex(ContractError,'adapter.clock'):s(self.pack,{})
        self.assertEqual(self.provider.call_count,1)
    def test_timeout_boundary_and_late_bill(self):
        s=self.session([0.,0.,1.],timeout_seconds=1.)
        s(self.pack,{})
        s=self.session([0.,0.,2.],timeout_seconds=1.);s.max_retries=0
        with self.assertRaisesRegex(ContractError,'adapter.transport'):s(self.pack,{})
        self.assertEqual(s.audit_snapshot()['confirmed_billed_cost'],.1)

class TimingTests(unittest.TestCase):
    def fixture(self,root):
        rows=[]
        for n,s in PROFILES:
            run=root/f'profile_run_{n}_{s}';run.mkdir()
            (run/'input_snapshot.json').write_text(json.dumps(generate_fleet(n_assets=n,seed=2011).as_dict()))
            (run/'audit.jsonl').write_text(''.join(json.dumps({'requested_samples':s})+'\n' for _ in range(n)))
            rows.append(dict(n_assets=n,samples=s,elapsed_seconds=1.,peak_traced_bytes=1,
                artifact_bytes=sum(p.stat().st_size for p in run.iterdir()),**dict.fromkeys(PHASES,.1)))
        return dict(measurements=rows,repeats=1,scope='fixture',environment=dict(python='test',system='test'),algorithm='fixture')
    def test_each_phase_cannot_exceed_total(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);original=self.fixture(root)
            for phase in PHASES:
                value=copy.deepcopy(original);value['measurements'][0][phase]=100.;value['measurements'][0]['elapsed_seconds']=0.
                (root/'performance.json').write_text(json.dumps(value))
                with self.subTest(phase=phase),self.assertRaisesRegex(ContractError,'performance.timing'):validate_performance(root)
    def test_rounding_tolerance_and_equal_boundary(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);value=self.fixture(root)
            for phase in PHASES:value['measurements'][0][phase]=0.
            for duration in (1.,1.+5e-10):
                value['measurements'][0]['evidence_build']=duration
                (root/'performance.json').write_text(json.dumps(value));validate_performance(root)
            value['measurements'][0]['evidence_build']=1.+1e-7
            (root/'performance.json').write_text(json.dumps(value))
            with self.assertRaisesRegex(ContractError,'performance.timing'):validate_performance(root)
