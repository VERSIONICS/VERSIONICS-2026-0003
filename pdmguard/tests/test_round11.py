import copy,json,math,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from pdmguard.adapters import AdapterSession,AdapterResult
from pdmguard.validation import ContractError
from pdmguard.experimental import simulate_review_queue
from pdmguard.research import probability_metrics,fit_calibration_bins
from pdmguard.performance import validate_performance,PROFILES,PHASES
from pdmguard.synth import generate_fleet

class Round11(unittest.TestCase):
    def billing_case(self,late=False):
        clock=[0.];calls=[]
        def provider(e,c):
            calls.append(1)
            if late:clock[0]+=2
            return AdapterResult({},billed_cost=10.)
        session=AdapterSession(provider,max_cost=.2,cost_bound_per_call=.1,
            max_retries=2,timeout_seconds=1,clock=lambda:clock[0])
        with self.assertRaisesRegex(ContractError,'adapter.cost_bound'):session({}, {})
        self.assertEqual(len(calls),1)
        self.assertTrue(session.audit_snapshot()['cost_breached'])
        self.assertEqual(session.audit_snapshot()['confirmed_billed_cost'],10.)
        self.assertEqual(session.audit_snapshot()['attempts'][0]['error_code'],'adapter.cost_bound')
        with self.assertRaisesRegex(ContractError,'adapter.cost_bound'):session({}, {})
        self.assertEqual(len(calls),1)
    def test_late_overbilling_no_retry(self):self.billing_case(True)
    def test_overbilling_stops_later_calls(self):self.billing_case(False)
    def test_bound_precedes_cancellation_and_clock_failure(self):
        for late_clock in (False,True):
            ticks=[0]
            def clock():
                ticks[0]+=1
                if late_clock and ticks[0]>2:raise KeyboardInterrupt()
                return 0.
            s=AdapterSession(lambda e,c:AdapterResult({},billed_cost=.2),
                clock=clock,max_cost=1,cost_bound_per_call=.1,cancelled=lambda:False)
            with self.assertRaisesRegex(ContractError,'adapter.cost_bound'):s({}, {})
            self.assertTrue(s.audit_snapshot()['cost_breached'])
    def test_late_within_bound_retains_bill_and_retries(self):
        now=[0.]
        def provider(e,c):now[0]+=2;return AdapterResult({},billed_cost=.05)
        s=AdapterSession(provider,clock=lambda:now[0],timeout_seconds=1,max_retries=1,
            max_cost=.2,cost_bound_per_call=.1)
        with self.assertRaisesRegex(ContractError,'adapter.transport'):s({}, {})
        a=s.audit_snapshot();self.assertEqual(a['calls'],2)
        self.assertFalse(a['cost_breached']);self.assertEqual(a['confirmed_billed_cost_decimal'],'0.10')
    def test_unknown_transport_billing(self):
        def provider(e,c):raise ConnectionError()
        s=AdapterSession(provider,max_retries=1)
        with self.assertRaisesRegex(ContractError,'adapter.transport'):s({}, {})
        self.assertEqual(s.audit_snapshot()['unknown_billing_attempts'],2)
    def test_probability_hand_oracle(self):
        # Four equally weighted cases: squared errors sum .5625; AUC wins 3.5/4.
        r=probability_metrics([(0.,0),(.5,0),(.5,1),(.75,1)])
        self.assertEqual(r['n'],4);self.assertEqual(r['brier'],.140625)
        self.assertEqual(r['auc'],.875)
        self.assertAlmostEqual(r['log_loss'],math.log(16/3)/4)
        self.assertEqual([x['n'] for x in r['reliability']],[1,0,2,1,0])
    def test_probability_empty_and_single_class(self):
        self.assertIsNone(probability_metrics([])['brier'])
        self.assertIsNone(probability_metrics([(.2,0),(.8,0)])['auc'])
    def test_calibration_hand_oracle(self):
        # Equality belongs to the right bin; missing severity is excluded;
        # Laplace smoothing gives 1/3, 1/2, 1/2, 2/3 including an empty bin.
        rows=[dict(severity=x,label=y) for x,y in [(0,0),(1,1),(1.5,0),(3,1),(None,1)]]
        bins=fit_calibration_bins(rows,[1,2,3])
        self.assertEqual(bins,[dict(n=1,events=0,probability=1/3),dict(n=2,events=1,probability=.5),
            dict(n=0,events=0,probability=.5),dict(n=1,events=1,probability=2/3)])
    def test_queue_hand_oracle(self):
        cases=[dict(case_id=k,arrival=a,service=s,cancel_at=c) for k,a,s,c in
            [('A',0.,2.,None),('B',0.,4.,1.),('C',1.,1.,None),('D',2.,1.,2.)]]
        q=simulate_review_queue(cases)
        self.assertEqual(q['states'],{'A':'resolved','B':'cancelled','C':'resolved','D':'cancelled'})
        self.assertEqual(q['started'],{'A':0.,'C':2.})
        self.assertEqual(q['finished'],{'B':1.,'A':2.,'D':2.,'C':3.})
        self.assertEqual(q['wait_times'],{'A':0.,'C':1.})
    def test_performance_structural_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);rows=[]
            for n,s in PROFILES:
                run=root/f'profile_run_{n}_{s}';run.mkdir()
                (run/'input_snapshot.json').write_text(json.dumps(generate_fleet(n_assets=n,seed=2011).as_dict()))
                (run/'audit.jsonl').write_text('\n'.join(json.dumps({'requested_samples':s}) for _ in range(n)))
                rows.append(dict(n_assets=n,samples=s,elapsed_seconds=1.,peak_traced_bytes=1,
                    artifact_bytes=sum(p.stat().st_size for p in run.iterdir()),**dict.fromkeys(PHASES,.1)))
            good=dict(measurements=rows,repeats=1,scope='diagnostic',environment=dict(python='3',system='test'),algorithm='quadratic')
            path=root/'performance.json'
            path.write_text(json.dumps(good));validate_performance(root)
            for key,value in [('elapsed_seconds',-1),('elapsed_seconds',float('nan')),('samples',True),
                    ('samples',5),('peak_traced_bytes',-1),('artifact_bytes',0),('evidence_build',-1)]:
                bad=copy.deepcopy(good);bad['measurements'][0][key]=value;path.write_text(json.dumps(bad))
                with self.subTest(key=key,value=value),self.assertRaises(ContractError):validate_performance(root)
            for rows in (good['measurements'][:-1],list(reversed(good['measurements']))):
                bad=copy.deepcopy(good);bad['measurements']=rows;path.write_text(json.dumps(bad))
                with self.assertRaises(ContractError):validate_performance(root)
