"""R13 sequential timing, callback sanitation and representable deadlines."""
import json,logging,io,tempfile,traceback,unittest
from pathlib import Path
from unittest.mock import Mock
from pdmguard.adapters import AdapterSession,AdapterResult
from pdmguard.validation import ContractError
from pdmguard.performance import PHASES,validate_performance
from pdmguard.tests import test_round12 as previous_tests
from pdmguard.tests.test_round8 import simple_fleet
from pdmguard.tests.test_round9 import payload
from pdmguard.evidence import build_evidence

class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.e=build_evidence(simple_fleet().assets[0],decision_cycle=5).as_dict()
        self.provider=Mock(side_effect=lambda e,c:AdapterResult(payload(e),billed_cost=.1))
    def test_sum_contradiction(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);v=previous_tests.TimingTests().fixture(p)
            for k in PHASES:v['measurements'][0][k]=.9
            (p/'performance.json').write_text(json.dumps(v))
            with self.assertRaisesRegex(ContractError,'performance.timing'):validate_performance(p)
    def test_sum_tolerance(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);v=previous_tests.TimingTests().fixture(p)
            for total in (1.,1.+5e-10,1.+1e-7):
                for k in PHASES:v['measurements'][0][k]=total/len(PHASES)
                (p/'performance.json').write_text(json.dumps(v))
                if total>1.+1e-8:
                    with self.assertRaisesRegex(ContractError,'performance.timing'):validate_performance(p)
                else:validate_performance(p)
    def test_precall_callback_sanitized(self):
        cb=Mock(side_effect=RuntimeError('PRIVATE_CALLBACK_MARKER'))
        s=AdapterSession(self.provider,cancelled=cb,max_retries=2)
        stream=io.StringIO();logger=logging.getLogger('r13');handler=logging.StreamHandler(stream);logger.addHandler(handler)
        try:
            try:s(self.e,{})
            except ContractError as ex:
                self.assertTrue(str(ex).startswith('adapter.cancel_callback:'))
                self.assertNotIn('PRIVATE_CALLBACK_MARKER',traceback.format_exc());logger.exception('safe')
            else:self.fail('expected callback error')
        finally:logger.removeHandler(handler)
        self.assertNotIn('PRIVATE_CALLBACK_MARKER',stream.getvalue());self.provider.assert_not_called()
        self.assertEqual(s.calls,0);self.assertEqual(s.audit_snapshot()['attempts'],[])
    def test_postcall_callback_retains_bill(self):
        cb=Mock(side_effect=[False,RuntimeError('PRIVATE_CALLBACK_MARKER')])
        s=AdapterSession(self.provider,cancelled=cb,max_cost=1,cost_bound_per_call=.2,max_retries=2)
        with self.assertRaisesRegex(ContractError,'adapter.cancel_callback'):s(self.e,{})
        a=s.audit_snapshot();self.assertEqual(self.provider.call_count,1)
        self.assertEqual(a['confirmed_billed_cost'],.1);self.assertEqual(a['reserved_cost'],.2)
        self.assertEqual(a['attempts'][0]['error_code'],'adapter.cancel_callback')
        self.assertNotIn('PRIVATE_CALLBACK_MARKER',json.dumps(a))
    def test_callback_truth_conversion_sanitized(self):
        class Bad:
            def __bool__(self):raise RuntimeError('PRIVATE_CALLBACK_MARKER')
        s=AdapterSession(self.provider,cancelled=lambda:Bad())
        with self.assertRaisesRegex(ContractError,'adapter.cancel_callback'):s(self.e,{})
        self.provider.assert_not_called()
    def test_normal_cancel_and_interrupt(self):
        for value in (True,KeyboardInterrupt()):
            s=AdapterSession(self.provider,cancelled=Mock(side_effect=[value]))
            with self.assertRaises(KeyboardInterrupt if isinstance(value,BaseException) else ContractError):s(self.e,{})
        self.provider.assert_not_called()
    def test_large_clock_unrepresentable_stops(self):
        for budget in (None,1.):
            s=AdapterSession(self.provider,clock=lambda:1e16,timeout_seconds=1.,max_elapsed_seconds=budget)
            for _ in range(2):
                with self.assertRaisesRegex(ContractError,'adapter.clock'):s(self.e,{})
            self.assertTrue(s.audit_snapshot()['clock_failed']);self.assertEqual(s.calls,0)
        self.provider.assert_not_called()
    def test_large_clock_representable_budget(self):
        s=AdapterSession(self.provider,clock=Mock(side_effect=[1e16]*3),timeout_seconds=2.,max_elapsed_seconds=3.)
        s(self.e,{})
        self.assertEqual(self.provider.call_args.args[1]['timeout_seconds'],2.)
        self.assertEqual(self.provider.call_args.args[1]['deadline_monotonic'],1e16+2.)
    def test_remaining_budget_uses_elapsed(self):
        s=AdapterSession(self.provider,clock=Mock(side_effect=[1e16]*3+[1e16+2.]*3),timeout_seconds=2.,max_elapsed_seconds=3.)
        s(self.e,{})
        with self.assertRaisesRegex(ContractError,'adapter.clock'):s(self.e,{})
        self.assertEqual(s.calls,1)
    def test_deadline_never_rounds_budget_up(self):
        from fractions import Fraction
        s=AdapterSession(self.provider,clock=lambda:.1,timeout_seconds=.2)
        s(self.e,{})
        deadline=self.provider.call_args.args[1]['deadline_monotonic']
        self.assertLessEqual(Fraction(deadline),Fraction(.1)+Fraction(.2));self.assertGreater(deadline,.1)
    def test_timeout_boundary_preserved(self):
        for end,ok in ((1.,True),(1.0001,False)):
            s=AdapterSession(self.provider,clock=Mock(side_effect=[0.,0.,end]),timeout_seconds=1.)
            if ok:s(self.e,{})
            else:
                with self.assertRaisesRegex(ContractError,'adapter.transport'):s(self.e,{})
