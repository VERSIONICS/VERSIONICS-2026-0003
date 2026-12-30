"""Sixth audit: inference condition identity and deterministic aggregation."""
import copy,json,random,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from pdmguard import generate_fleet,run_pipeline,score_run,ContractError
from pdmguard.pipeline import budget_baseline,fixed_threshold_variant
from pdmguard.records import validate_records
from pdmguard.evidence import build_evidence,narrate
from pdmguard.run_io import save_run,verify_run,file_hash
from pdmguard.validation import digest,canonical_json
from pdmguard.benchmark import aggregate,METRICS,run_benchmark


def live(pack,context):
    return {'asset_id':pack['asset_id'],'evidence_id':pack['evidence_id'],
            'hypothesis':context['note'],'claims':[],'recommendation':'defer','stated_confidence':.8}


class InferenceContextTests(unittest.TestCase):
    def setUp(self):
        self.f=generate_fleet(n_assets=2);self.rows=run_pipeline(self.f,'P2')

    def test_score_keeps_generation_condition(self):
        evaluation=copy.deepcopy(self.f);evaluation.bias='B5';evaluation.context_note='different'
        original=score_run(self.rows,self.f,'P2');changed=score_run(self.rows,evaluation,'P2')
        self.assertEqual(original,changed);self.assertEqual(changed.bias,'none')

    def test_actual_B5_generation_keeps_B5_condition(self):
        self.f.bias='B5';self.f.context_note='framing';rows=run_pipeline(self.f,'P2')
        self.f.bias='none';self.f.context_note=''
        self.assertEqual(score_run(rows,self.f,'P2').bias,'B5')

    def test_evaluation_relabels_and_reprices_remain_valid(self):
        evaluation=copy.deepcopy(self.f);evaluation.policy_cost_ratio=None;evaluation.bias='B4'
        for a in evaluation.assets:a.needs_maintenance=not a.needs_maintenance
        s=score_run(self.rows,evaluation,'P2',evaluation_cost_ratio=2.)
        expected=sum(1 if r['decision']=='act' and not a.needs_maintenance else 2 if r['decision']=='defer' and a.needs_maintenance else 0 for r,a in zip(self.rows,evaluation.assets))
        self.assertEqual(s.cost,expected);self.assertEqual(s.evaluation_cost_ratio,2.);self.assertEqual(s.bias,'none')

    def test_context_is_an_independent_snapshot(self):
        self.f.context_note='changed later'
        self.assertEqual(self.rows[0]['trace']['inference_context'],{'bias':'none','context_note':''})

    def test_live_save_changed_note_rejected(self):
        rows=run_pipeline(self.f,adapter='live',live_fn=live);self.f.context_note='changed later'
        with tempfile.TemporaryDirectory() as t:
            out=Path(t)/'run'
            with self.assertRaises(ContractError):save_run(self.f,rows,out,{})
            self.assertFalse(out.exists())

    def test_template_save_changed_condition_rejected(self):
        self.f.bias='B5'
        with tempfile.TemporaryDirectory() as t,self.assertRaises(ContractError):save_run(self.f,self.rows,Path(t)/'run',{})

    def test_replay_save_changed_note_rejected(self):
        fixtures={a.asset_id:[n.as_dict() for n in narrate(build_evidence(a,decision_cycle=self.f.decision_cycle),a,self.f,samples=3)] for a in self.f.assets}
        rows=run_pipeline(self.f,adapter='replay',fixtures=fixtures);self.f.context_note='other'
        with tempfile.TemporaryDirectory() as t,self.assertRaises(ContractError):save_run(self.f,rows,Path(t)/'run',{},fixtures)

    def test_live_roundtrip_without_provider_reexecution(self):
        rows=run_pipeline(self.f,adapter='live',live_fn=live)
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/'run';save_run(self.f,rows,root,{})
            with patch('pdmguard.run_io._reconstruct',side_effect=AssertionError('no provider calls')):
                for option in (False,True):self.assertEqual(verify_run(root,option)['checks']['inference_context'],'bound_to_input')

    def test_rehashed_live_input_context_rejected(self):
        rows=run_pipeline(self.f,adapter='live',live_fn=live)
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/'run';save_run(self.f,rows,root,{})
            f=json.loads((root/'input_snapshot.json').read_text());f['context_note']='changed';f['bias']='B5'
            (root/'input_snapshot.json').write_text(json.dumps(f));m=json.loads((root/'run_manifest.json').read_text())
            m['input_sha256']=digest(f);m['run_id']=digest({k:v for k,v in m.items() if k not in ('run_id','files','manifest_sha256')})
            (root/'audit.jsonl').write_text(''.join(canonical_json(dict(r,run_id=m['run_id']))+'\n' for r in rows))
            m['files']={n:file_hash(root/n) for n in m['files']};m['manifest_sha256']=digest({k:v for k,v in m.items() if k!='manifest_sha256'})
            (root/'run_manifest.json').write_text(json.dumps(m))
            with self.assertRaises(ContractError):verify_run(root,False)

    def test_mixed_context_records_rejected(self):
        other=copy.deepcopy(self.f);other.bias='B5';other.context_note='framing'
        mixed=[self.rows[0],run_pipeline(other,'P2')[1]]
        with self.assertRaises(ContractError):validate_records(mixed)

    def test_mixed_policy_cost_records_rejected(self):
        first=run_pipeline(self.f,'P6');self.f.policy_cost_ratio=None;second=run_pipeline(self.f,'P6')
        with self.assertRaises(ContractError):validate_records([first[0],second[1]])

    def test_malformed_context_rejected(self):
        for value in ({},{'bias':'B9','context_note':''},{'bias':'none','context_note':False}):
            rows=copy.deepcopy(self.rows)
            for r in rows:r['trace']['inference_context']=value
            with self.subTest(value=value),self.assertRaises(ContractError):validate_records(rows)

    def test_transforms_preserve_original_condition(self):
        p5=fixed_threshold_variant(run_pipeline(self.f,'P5'),20.)
        risk=budget_baseline(run_pipeline(self.f,'P6'),1)
        self.f.bias='B5'
        self.assertEqual(score_run(p5,self.f,'P5').bias,'none')
        self.assertEqual(score_run(risk,self.f,'RISK').bias,'none')


class AggregateOrderingTests(unittest.TestCase):
    def rows(self):
        return [dict({k:(int(v) if k in ('false_alarms','misses','escalations','escalated_failures') else v if k in ('cost','dcr') else v/100) for k in METRICS},fleet_seed=2001+i,bias='none',pipeline='P4') for i,v in enumerate([0.,1.,4.,9.,16.,25.,36.,49.,64.,81.])]

    def test_reversed_and_shuffled_fleets_are_identical(self):
        rows=self.rows();expected=aggregate(rows,('bias','pipeline'));shuffled=copy.deepcopy(rows);random.Random(37).shuffle(shuffled)
        self.assertEqual(expected,aggregate(list(reversed(rows)),('bias','pipeline')))
        self.assertEqual(expected,aggregate(shuffled,('bias','pipeline')))
        self.assertEqual((expected[0]['cost_ci_low'],expected[0]['cost_ci_high']),(13.2,46.5))

    def test_null_metrics_keep_same_order_and_denominator(self):
        rows=self.rows();rows[3]['pdi']=None;rows[7]['pdi']=None
        a=aggregate(rows,('bias','pipeline'));b=aggregate(rows[::-1],('bias','pipeline'))
        self.assertEqual(a,b);self.assertEqual(a[0]['pdi_valid_seeds'],8)

    def test_input_order_and_content_are_unchanged(self):
        rows=self.rows()[::-1];before=copy.deepcopy(rows);aggregate(rows,('bias','pipeline'));self.assertEqual(rows,before)

    def test_nonfinite_groups_are_rejected(self):
        for value in (float('nan'),float('inf'),-float('inf')):
            rows=self.rows();rows[0]['bias']=value
            with self.subTest(value=value),self.assertRaises(ContractError):aggregate(rows,('bias','pipeline'))

    def test_container_groups_are_rejected(self):
        for value in ([],{},('none',)):
            rows=self.rows();rows[0]['bias']=value
            with self.subTest(value=value),self.assertRaises(ContractError):aggregate(rows,('bias','pipeline'))

    def test_boolean_and_number_group_identities_are_distinct(self):
        a=self.rows()[0];b=copy.deepcopy(a);a['group_marker']=True;b['group_marker']=1
        result=aggregate([a,b],('group_marker','pipeline'))
        self.assertEqual(len(result),2);self.assertEqual({type(r['group_marker']) for r in result},{bool,int})

    def test_null_group_identity_is_valid(self):
        rows=self.rows()
        for r in rows:r['capacity']=None
        result=aggregate(rows,('pipeline','capacity'));self.assertIsNone(result[0]['capacity']);self.assertEqual(result[0]['cost_valid_seeds'],10)

    def test_paired_intervals_do_not_depend_on_seed_argument_order(self):
        with tempfile.TemporaryDirectory() as t:
            a=Path(t)/'a';b=Path(t)/'b'
            run_benchmark(a,seeds=[2001,2002],n_assets=2);run_benchmark(b,seeds=[2002,2001],n_assets=2)
            for name in ('summary.json','paired_cost_differences.csv'):
                self.assertEqual((a/name).read_bytes(),(b/name).read_bytes())
