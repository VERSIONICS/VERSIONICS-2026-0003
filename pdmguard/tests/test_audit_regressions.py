"""Adversarial and metamorphic regressions for the 1.0.1 audit findings."""
import copy
import contextlib
import io
import json
import math
import tempfile
import unittest
from pathlib import Path
from pdmguard import *
from pdmguard.evidence import REQUIRED_FACTS
from pdmguard.cli import main, _write_fleet, _read_fleet

class AuditRegressionTests(unittest.TestCase):
    def setUp(self):
        self.f=generate_fleet(n_assets=12);self.a=self.f.assets[0]
        self.pack=build_evidence(self.a,decision_cycle=39)
        cs=[Claim(x.text,x.channel,x.kind,x.value,x.unit,x.fid) for x in self.pack.facts]
        self.n=Narrative(self.a.asset_id,'test',cs,'defer',1.,'replay',self.pack.evidence_id)
    def one(self,n=None,p='P4'):
        f=copy.deepcopy(self.f);f.assets=f.assets[:1]
        return run_pipeline(f,pipeline=p,adapter='replay',samples=1,fixtures={self.a.asset_id:[(n or self.n).as_dict()]})[0]
    def test_S01_channel_and_kind_binding(self):
        for field,value in [('channel','bearing_temp'),('kind','exceedance')]:
            n=copy.deepcopy(self.n);c=next(c for c in n.claims if c.cites=='vibration_rms.level');setattr(c,field,value)
            r=verify_narrative(n,self.pack)
            self.assertIn(field,[v.reason for v in r.verdicts]);self.assertFalse(r.complete)
            self.assertEqual(self.one(n,'P3')['decision'],'abstain')
    def test_S02_duplicates_are_idempotent(self):
        a=self.one(p='P3');n=copy.deepcopy(self.n);n.claims*=20;b=self.one(n,'P3')
        for k in ('priority','decision','confidence','retained_claims'):self.assertEqual(a[k],b[k])
    def test_S02_conflicting_duplicates_rejected(self):
        n=copy.deepcopy(self.n);c=copy.deepcopy(n.claims[0]);c.value*=1.01;n.claims.append(c)
        r=verify_narrative(n,self.pack)
        self.assertIn('conflicting_duplicate',[v.reason for v in r.verdicts]);self.assertNotIn(c.cites,[c.cites for c in r.kept])
    def test_S02_tolerance_cannot_move_decision(self):
        n=copy.deepcopy(self.n)
        for c in n.claims:c.value*=1.0499
        a=self.one(p='P3');b=self.one(n,'P3')
        self.assertEqual(a['priority'],b['priority']);self.assertEqual(a['decision'],b['decision'])
    def test_S03_empty_claims_fail_closed(self):
        self.n.claims=[];self.assertEqual(verify_narrative(self.n,self.pack).supported_fraction,0)
        for p in ('P3','P4','A1','A2'):
            r=self.one(p=p);self.assertEqual(r['decision'],'abstain');self.assertEqual(r['confidence'],0)
    def test_S03_each_required_fact_is_required(self):
        for fid in REQUIRED_FACTS:
            n=copy.deepcopy(self.n);n.claims=[c for c in n.claims if c.cites!=fid]
            self.assertEqual(self.one(n)['decision'],'abstain')
    def test_S03_missing_channels_and_stale_data_abstain(self):
        for mode in ('oil_only','stale'):
            f=copy.deepcopy(self.f)
            for a in f.assets:a.readings=[r for r in a.readings if r.channel=='oil_pressure' or (mode=='stale' and r.cycle<35)]
            for p in ('P4','P5','P6'):self.assertTrue(all(r['decision']=='abstain' for r in run_pipeline(f,pipeline=p)))
    def test_S04_future_observations_and_logs_invariant(self):
        before={p:run_pipeline(self.f,pipeline=p) for p in PIPELINES};f=copy.deepcopy(self.f)
        for a in f.assets:
            for i in range(40,52):a.readings.append(Reading(a.asset_id,i,'bearing_temp',999.,'degC'))
            a.log.append({'cycle':45,'kind':'major','text':'future'})
        for p in PIPELINES:self.assertEqual(before[p],run_pipeline(f,pipeline=p),p)
    def test_S04_explicit_decision_time_required(self):
        with self.assertRaises(ValueError):build_evidence(self.a)
    def test_S05_reading_order_invariant(self):
        before=run_pipeline(self.f)
        for a in self.f.assets:a.readings.reverse()
        self.assertEqual(before,run_pipeline(self.f))
    def test_S05_actual_cycle_spacing(self):
        a=copy.deepcopy(self.a);a.readings=[Reading(a.asset_id,0,'bearing_temp',60.,'degC'),Reading(a.asset_id,10,'bearing_temp',70.,'degC')]
        self.assertEqual(build_evidence(a,decision_cycle=10).numeric('trend','bearing_temp').value,1.)
    def test_S06_identity_units_types_and_duplicates(self):
        for field,val in [('asset_id','other'),('unit','m/s'),('value',float('nan')),('value','12'),('cycle',True)]:
            f=copy.deepcopy(self.f);setattr(f.assets[0].readings[0],field,val)
            with self.assertRaises(ValueError):run_pipeline(f)
        self.f.assets[0].readings.append(copy.deepcopy(self.f.assets[0].readings[0]))
        with self.assertRaises(ValueError):run_pipeline(self.f)
    def test_S06_empty_negative_cost_duplicate_ids(self):
        for mut in ('empty','negative','duplicate'):
            f=copy.deepcopy(self.f)
            if mut=='empty':f.assets=[]
            elif mut=='negative':f.cost_ratio=-10
            else:f.assets.append(copy.deepcopy(f.assets[0]))
            with self.assertRaises(ValueError):run_pipeline(f)
    def test_S06_cli_invalid_imports_exit_two(self):
        with tempfile.TemporaryDirectory() as t:
            for mode in ('empty','criticality','string','negative','nan','bool_label'):
                d=self.f.as_dict()
                if mode=='empty':d['assets']=[]
                if mode=='criticality':d['assets'][0]['criticality']='urgent'
                if mode=='string':d['assets'][0]['readings'][0]['value']='bad'
                if mode=='negative':d['cost_ratio']=-10
                if mode=='nan':d['assets'][0]['readings'][0]['value']=float('nan')
                if mode=='bool_label':d['assets'][0]['needs_maintenance']='false'
                path=Path(t)/(mode+'.json');path.write_text(json.dumps(d));out=Path(t)/mode;err=io.StringIO()
                with contextlib.redirect_stderr(err):code=main(['run',str(path),'-o',str(out)])
                self.assertEqual(code,2);self.assertNotIn('Traceback',err.getvalue());self.assertFalse((out/'score.json').exists())
    def test_S07_nonfinite_confidence_identity_and_version(self):
        for field,val in [('stated_confidence',float('nan')),('stated_confidence',float('inf')),('stated_confidence',1.1),('asset_id','other'),('evidence_id','stale')]:
            n=copy.deepcopy(self.n);setattr(n,field,val)
            with self.assertRaises(ValueError):self.one(n)
    def test_S07_replay_shortage_and_malformed_records(self):
        for fixtures in ({self.a.asset_id:[self.n.as_dict()]},{self.a.asset_id:[{}]*3}):
            with self.assertRaises(ValueError):narrate(self.pack,self.a,self.f,adapter='replay',samples=3,fixtures=fixtures)
    def test_S08_tau_ties_and_degeneracy(self):
        self.assertEqual(kendall_tau([1,1,2],[1,1,2]),1.);self.assertEqual(kendall_tau([1,1,2],[2,2,1]),-1.)
        self.assertAlmostEqual(kendall_tau([1,1,2],[1,2,3]),2/math.sqrt(6))
        for a,b in [([],[]),([1],[1]),([1,1],[2,3])]:self.assertIsNone(kendall_tau(a,b))
        with self.assertRaises(ValueError):kendall_tau([1],[1,2])
    def test_S09_trace_reproduces_decisions(self):
        with tempfile.TemporaryDirectory() as t:
            inp=Path(t)/'f.json';out=Path(t)/'run';_write_fleet(self.f,inp)
            with contextlib.redirect_stdout(io.StringIO()):self.assertEqual(main(['run',str(inp),'-o',str(out)]),0)
            m=json.loads((out/'run_manifest.json').read_text());rows=[json.loads(x) for x in (out/'audit.jsonl').read_text().splitlines()]
            fresh=run_pipeline(_read_fleet(out/'input_snapshot.json'),**m['parameters'])
            for r in rows:self.assertEqual(r.pop('run_id'),m['run_id'])
            self.assertEqual(rows,fresh);self.assertIn('verifications',rows[0]['trace'])
    def test_S10_unlabeled_inference_and_separate_evaluation(self):
        f=without_labels(self.f);self.assertEqual(run_pipeline(f),run_pipeline(self.f))
        self.assertTrue(all('truth' not in r for r in run_pipeline(f)))
        with self.assertRaises(ValueError):score_run(run_pipeline(f),f,'P4')
    def test_E01_B2_paired_negative_control(self):
        f=generate_fleet(n_assets=12,bias='B2')
        for a,b in zip(self.f.assets,f.assets):
            da,db=a.as_dict(),b.as_dict();da.pop('log');db.pop('log');self.assertEqual(da,db)
        for p in PIPELINES:
            reference=run_pipeline(self.f,pipeline=p);control=run_pipeline(f,pipeline=p)
            # Schema 1.6 now preserves the condition label. Every other decision,
            # evidence and narrative field must still be identical for B2.
            for a,b in zip(reference,control):
                self.assertEqual(a['trace'].pop('inference_context'),{'bias':'none','context_note':''})
                self.assertEqual(b['trace'].pop('inference_context'),{'bias':'B2','context_note':''})
            self.assertEqual(reference,control)
    def test_E01_B3_only_temperature_changes(self):
        f=generate_fleet(n_assets=12,bias='B3')
        for a,b in zip(self.f.assets,f.assets):
            da,db=a.as_dict(),b.as_dict();ra,rb=da.pop('readings'),db.pop('readings');self.assertEqual(da,db)
            for x,y in zip(ra,rb):
                if x['channel']!='bearing_temp':self.assertEqual(x,y)
                else:self.assertEqual({k:v for k,v in x.items() if k!='value'},{k:v for k,v in y.items() if k!='value'})
    def test_E02_disjoint_development_and_test(self):
        a=generate_fleet(n_assets=300,seed=1001,split='development');b=generate_fleet(seed=2001,split='test')
        self.assertFalse(set(a.by_id())&set(b.by_id()));self.assertNotEqual(a.assets[0].readings[0].value,b.assets[0].readings[0].value)
    def test_E03_policy_cost_does_not_reprice_given_decisions(self):
        rows=run_pipeline(self.f,pipeline='P2');base=score_run(rows,self.f,'P2').cost
        self.f.policy_cost_ratio=None;self.f.bias='B4';self.assertEqual(score_run(rows,self.f,'P2').cost,base)
        self.assertEqual(self.f.cost_ratio,10.);self.assertEqual(run_pipeline(self.f)[0]['cost_assumption'],'symmetric_fallback_r1')
    def test_E04_denominators_and_human_sensitivity(self):
        rows=run_pipeline(self.f,pipeline='HUMAN');s=score_run(rows,self.f,'HUMAN')
        self.assertIsNone(s.selective_error);self.assertEqual(s.coverage,0.)
        h=score_run(rows,self.f,'HUMAN',human_false_negative_rate=.1,human_false_positive_rate=.1,human_capacity=2,queue_delay_cost=1.)
        self.assertGreater(h.cost,s.cost);self.assertEqual(h.queued_cases,10)
    def test_E05_matched_samples_and_budget(self):
        for p in ('P1','P2','P3','P4','A1','A2'):self.assertTrue(all(r['effective_samples']==3 for r in run_pipeline(self.f,pipeline=p)))
        baseline=run_pipeline(self.f,pipeline='P6')
        for method in ('risk','random'):
            rows=budget_baseline(baseline,4,method);self.assertEqual(sum(r['escalated'] for r in rows),4)
            self.assertEqual(rows,budget_baseline(baseline,4,method))
    def test_E05_config_switches(self):
        self.assertEqual(len(run_pipeline(self.f,config=PipelineConfig(False,True,False,False))),12)
        with self.assertRaises(ValueError):run_pipeline(self.f,config=PipelineConfig(True,False,True,True))

if __name__=='__main__':unittest.main()
