"""Regressions from the independent 1.1.0 audit; no real provider is contacted."""
import contextlib,copy,io,json,math,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from pdmguard import *
from pdmguard.evidence import evidence_from_dict,_decode
from pdmguard.guard import severity_probability
from pdmguard.validation import number,integer
from pdmguard.cli import save_run,verify_run,main,_write_fleet

class RoundTwoTests(unittest.TestCase):
    def setUp(self):
        self.f=generate_fleet(n_assets=4)
        self.a=self.f.assets[0];self.pack=build_evidence(self.a,decision_cycle=39)
        self.n=Narrative(self.a.asset_id,'audit',[Claim(x.text,x.channel,x.kind,x.value,x.unit,x.fid) for x in self.pack.facts],'defer',1.,'replay',self.pack.evidence_id)
        self.v=verify_narrative(self.n,self.pack)
    def save(self,t,records=None,**kw):
        rows=records if records is not None else run_pipeline(self.f,'P4')
        return save_run(self.f,rows,t,{},**kw)
    def test_R201_stale_verification_rejected(self):
        n=copy.deepcopy(self.n);n.claims=[]
        with self.assertRaises(ContractError):gate([n],[self.v],self.pack,10.)
    def test_R201_altered_verification_rejected(self):
        for field,val in [('decision_severity',1000.),('supported_fraction',2.),('complete',False),('kept',[]),('narrative_id','fake')]:
            v=copy.deepcopy(self.v);setattr(v,field,val)
            with self.subTest(field=field),self.assertRaises(ContractError):gate([self.n],[v],self.pack,10.)
    def test_R201_regenerated_narrative_must_be_current(self):
        n=copy.deepcopy(self.n);n.claims[0].value+=999
        v=verify_narrative(n,self.pack,regenerate=lambda *args:self.n)
        self.assertEqual(v.regenerated,1)
        with self.assertRaises(ContractError):gate([n],[v],self.pack,10.)
        final=_decode(v.verified_narrative,self.pack,'replay')
        self.assertIn(gate([final],[v],self.pack,10.).decision,('act','defer'))
    def test_R201_gate_parameters_validated(self):
        for kw in ({'act_severity':float('nan')},{'act_severity':0},{'cost_sensitive':'false'},{'escalation':0}):
            with self.subTest(kw=kw),self.assertRaises(ContractError):gate([self.n],[self.v],self.pack,10.,**kw)
    def test_R202_pack_mutation_rejected(self):
        for field in ('facts','coverage','missing_required','observations','settings'):
            p=copy.deepcopy(self.pack)
            if field=='facts':p.facts[0].value+=1
            elif field=='coverage':p.coverage['bearing_temp']['count']=0
            elif field=='missing_required':p.missing_required=['bearing_temp.trend']
            elif field=='observations':p.observations[0]['value']+=1
            else:p.settings['max_age']=999
            with self.subTest(field=field),self.assertRaises(ContractError):verify_narrative(self.n,p)
    def test_R202_serialized_evidence_roundtrip(self):
        p=evidence_from_dict(json.loads(json.dumps(self.pack.as_dict())))
        self.assertEqual(self.v.as_dict(),verify_narrative(self.n,p).as_dict())
    def test_R203_invalid_claim_counters(self):
        for field,val in [('claims',-1),('unsupported',1000),('retained_claims',-1),('residual_unsupported',1000),('claims',True)]:
            rows=run_pipeline(self.f,'P2');rows[0][field]=val
            with self.subTest(field=field),self.assertRaises(ContractError):score_run(rows,self.f,'P2')
    def test_R203_boolean_flags_are_strict(self):
        for field in ('escalated','missing_critical'):
            rows=run_pipeline(self.f,'P4');rows[0][field]=int(rows[0][field])
            with self.assertRaises(ContractError):score_run(rows,self.f,'P4')
    def test_R203_wrong_decision_time(self):
        rows=run_pipeline(self.f,'P4');self.f.decision_cycle-=1
        with self.assertRaises(ContractError):score_run(rows,self.f,'P4')
    def test_R203_wrong_observations(self):
        rows=run_pipeline(self.f,'P4');self.f.assets[0].readings[-1].value+=.1
        with self.assertRaises(ContractError):score_run(rows,self.f,'P4')
    def test_R203_relabeling_and_repricing_allowed(self):
        rows=run_pipeline(self.f,'P5')
        for a in self.f.assets:a.needs_maintenance=not a.needs_maintenance
        self.f.policy_cost_ratio=None
        s=score_run(rows,self.f,'P5',evaluation_cost_ratio=2.)
        self.assertEqual(s.selective_error,1.)
    def test_R203_malformed_record_is_contract_error(self):
        rows=run_pipeline(self.f,'P4');del rows[0]['trace']
        with self.assertRaises(ContractError):score_run(rows,self.f,'P4')
    def test_R203_nonfinite_priority_without_urgency(self):
        rows=run_pipeline(self.f,'P4');rows[0]['priority']=math.nan;self.f.assets[0].urgency=None
        with self.assertRaises(ContractError):score_run(rows,self.f,'P4')
    def test_R204_computational_limits_cli(self):
        for val in (1e308,10**400):
            with self.assertRaises(ContractError):number(val,'reading')
        with self.assertRaises(ContractError):integer(2**53,'cycle')
        with tempfile.TemporaryDirectory() as t:
            d=self.f.as_dict();d['assets'][0]['readings'][0]['value']=1e308
            inp=Path(t)/'f.json';inp.write_text(json.dumps(d));err=io.StringIO()
            with contextlib.redirect_stderr(err):code=main(['run',str(inp),'-o',str(Path(t)/'out')])
            self.assertEqual(code,2);self.assertNotIn('Traceback',err.getvalue());self.assertFalse((Path(t)/'out').exists())
    def test_R204_subnormal_action_threshold(self):
        for sev in (0.,1.,5e-324):self.assertTrue(math.isfinite(severity_probability(sev,5e-324)))
    def test_R205_save_rejects_false_parameters(self):
        with tempfile.TemporaryDirectory() as t,self.assertRaises(ContractError):save_run(self.f,run_pipeline(self.f,'P4'),t,{'pipeline':'P1'})
    def test_R205_save_rejects_false_score(self):
        rows=run_pipeline(self.f,'P4');s=score_run(rows,self.f,'P4');s.values['cost']+=1
        with tempfile.TemporaryDirectory() as t,self.assertRaises(ContractError):self.save(t,rows,score=s)
        s=score_run(rows,self.f,'P4');s.values['pipeline']='P1'
        with tempfile.TemporaryDirectory() as t,self.assertRaises(ContractError):self.save(t,rows,score=s)
    def test_R205_save_rejects_unrelated_fixtures(self):
        with tempfile.TemporaryDirectory() as t,self.assertRaises(ContractError):self.save(t,fixtures={'stale':[]})
    def test_R205_previous_run_is_preserved(self):
        with tempfile.TemporaryDirectory() as t:
            self.save(t);before={p.name:p.read_bytes() for p in Path(t).iterdir()}
            with self.assertRaises(ContractError):self.save(t)
            self.assertEqual(before,{p.name:p.read_bytes() for p in Path(t).iterdir()})
    def test_R205_partial_write_never_publishes(self):
        with tempfile.TemporaryDirectory() as t:
            out=Path(t)/'run'
            with patch('pdmguard.cli._rows_to_csv',side_effect=OSError('injected write failure')):
                with self.assertRaises(OSError):self.save(out)
            self.assertFalse(out.exists());self.assertEqual(list(Path(t).iterdir()),[])
    def test_R205_verify_template_with_human_assumptions(self):
        rows=run_pipeline(self.f,'P4');s=score_run(rows,self.f,'P4',human_false_negative_rate=.1,human_capacity=1,queue_delay_cost=2)
        with tempfile.TemporaryDirectory() as t:
            m=self.save(t,rows,score=s);v=verify_run(t)
            self.assertTrue(v['valid']);self.assertEqual(v['reconstruction'],'exact')
            self.assertEqual(m['evaluation']['human_capacity'],1)
    def test_R205_verify_replay(self):
        fixtures={a.asset_id:[n.as_dict() for n in narrate(build_evidence(a,decision_cycle=39),a,self.f,samples=3)] for a in self.f.assets}
        rows=run_pipeline(self.f,adapter='replay',fixtures=fixtures)
        with tempfile.TemporaryDirectory() as t:
            save_run(self.f,rows,t,{},fixtures=fixtures);self.assertTrue(verify_run(t)['valid'])
    def test_R205_file_changes_detected(self):
        for name in ('input_snapshot.json','audit.jsonl','decisions.csv','score.json'):
            with self.subTest(file=name),tempfile.TemporaryDirectory() as t:
                self.save(t);p=Path(t)/name;p.write_bytes(p.read_bytes()+b'\n')
                with self.assertRaises(ContractError):verify_run(t)
    def test_R205_manifest_changes_detected(self):
        with tempfile.TemporaryDirectory() as t:
            self.save(t);p=Path(t)/'run_manifest.json';d=json.loads(p.read_text());d['parameters']['samples']=10;p.write_text(json.dumps(d))
            with self.assertRaises(ContractError):verify_run(t)
            p.write_text('[]')
            with self.assertRaises(ContractError):verify_run(t)
    def test_R205_unexpected_file_detected(self):
        with tempfile.TemporaryDirectory() as t:
            self.save(t);(Path(t)/'fixture_snapshot.json').write_text('{}')
            with self.assertRaises(ContractError):verify_run(t)
    def test_R206_budget_provenance_and_input_type(self):
        base=run_pipeline(self.f,'P6');rows=budget_baseline(base,2,'risk',seed=123)
        self.assertEqual(sum(r['trace']['budget']['selected'] for r in rows),2)
        self.assertTrue(all(r['trace']['budget']['seed']==123 for r in rows))
        with self.assertRaises(ContractError):budget_baseline(run_pipeline(self.f,'P5'),2)
    def test_R206_budget_run_reconstructs(self):
        rows=budget_baseline(run_pipeline(self.f,'P6'),2,'random',seed=13)
        with tempfile.TemporaryDirectory() as t:
            self.save(t,rows,score=score_run(rows,self.f,'RANDOM'));self.assertEqual(verify_run(t)['reconstruction'],'exact')
    def test_R205_unlabeled_cli_snapshot(self):
        with tempfile.TemporaryDirectory() as t:
            inp=Path(t)/'f.json';out=Path(t)/'out';_write_fleet(without_labels(self.f),inp)
            with contextlib.redirect_stdout(io.StringIO()):code=main(['run',str(inp),'-o',str(out)])
            self.assertEqual(code,0);self.assertEqual(json.loads((out/'score.json').read_text())['status'],'unavailable')
            self.assertTrue(verify_run(out)['valid'])

if __name__=='__main__':unittest.main()
