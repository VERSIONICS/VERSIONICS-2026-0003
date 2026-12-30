"""Fifth audit regressions: time boundaries, evidence, replay and fleet units."""
import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from pdmguard import generate_fleet,run_pipeline,score_run,PipelineConfig,ContractError
from pdmguard.synth import Reading
from pdmguard.evidence import (build_evidence,validate_evidence,evidence_from_dict,narrate,
                               _ungrounded_claims,severity_from_facts)
from pdmguard.run_io import save_run,verify_run,file_hash
from pdmguard.benchmark import aggregate,METRICS
from pdmguard.validation import digest,canonical_json
import random


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.f=generate_fleet(n_assets=2)
        for a in self.f.assets:
            a.readings=[r for r in a.readings if r.channel!='vibration_rms' or r.cycle==20]
    def test_P1_ignores_stale_channel(self):
        rows=run_pipeline(self.f,'P1');other=copy.deepcopy(self.f)
        for a in other.assets:
            next(r for r in a.readings if r.channel=='vibration_rms').value+=100
        self.assertEqual(rows,run_pipeline(other,'P1'))
        self.assertEqual(score_run(rows,self.f,'P1'),score_run(rows,other,'P1'))
    def test_custom_ungrounded_ignores_stale_channel(self):
        cfg=PipelineConfig(False,False,False,False)
        rows=run_pipeline(self.f,'custom',config=cfg)
        for a in self.f.assets:a.readings=[r for r in a.readings if r.cycle!=20]
        self.assertEqual(rows,run_pipeline(self.f,'custom',config=cfg))
    def test_boundary_includes_left_and_right_excludes_future(self):
        a=self.f.assets[0];a.readings=[Reading(a.asset_id,c,'vibration_rms',v,'mm/s') for c,v in ((27,99.),(28,2.),(39,3.),(40,999.))]
        def claims(end):return _ungrounded_claims(a,random.Random(7),end,28)
        only=copy.deepcopy(a);only.readings=[a.readings[1]]
        self.assertEqual(claims(28),_ungrounded_claims(only,random.Random(7),28,28))
        only.readings=[a.readings[2]]
        self.assertEqual(claims(39),_ungrounded_claims(only,random.Random(7),39,28))
    def test_empty_channel_creates_no_level_or_trend(self):
        rows=run_pipeline(self.f,'P1')
        self.assertTrue(all(c['channel']!='vibration_rms' for r in rows for n in r['trace']['narratives'] for c in n['claims']))
    def test_in_window_change_remains_bound(self):
        rows=run_pipeline(self.f,'P1');self.f.assets[0].readings[-1].value+=1
        with self.assertRaises(ContractError):score_run(rows,self.f,'P1')


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        f=generate_fleet(n_assets=1);self.a=f.assets[0]
        self.p=build_evidence(self.a,decision_cycle=f.decision_cycle)
    def rejected(self,change):
        p=copy.deepcopy(self.p);change(p);p.evidence_id=p.content_id()
        with self.assertRaises(ContractError):validate_evidence(p)
        with self.assertRaises(ContractError):evidence_from_dict(p.as_dict())
    def test_rehashed_wrong_units(self):self.rejected(lambda p:setattr(p.by_id()['bearing_temp.trend'],'unit','mm/s'))
    def test_rehashed_wrong_reading_count(self):self.rejected(lambda p:setattr(p,'n_readings',0))
    def test_rehashed_wrong_derived_value(self):self.rejected(lambda p:setattr(p.by_id()['bearing_temp.trend'],'value',999.))
    def test_rehashed_wrong_derived_text(self):self.rejected(lambda p:setattr(p.by_id()['bearing_temp.trend'],'text','invented'))
    def test_rehashed_wrong_coverage(self):self.rejected(lambda p:p.coverage['bearing_temp'].update(count=999))
    def test_rehashed_wrong_missing(self):self.rejected(lambda p:p.missing_required.append('bearing_temp.trend'))
    def test_rehashed_wrong_window(self):self.rejected(lambda p:setattr(p,'window',(0,p.decision_cycle)))
    def test_rehashed_observation_identity(self):self.rejected(lambda p:p.observations[0].update(asset_id='other'))
    def test_rehashed_duplicate_observation(self):self.rejected(lambda p:p.observations.append(copy.deepcopy(p.observations[0])))
    def test_rehashed_wrong_observation_unit(self):self.rejected(lambda p:p.observations[0].update(unit='wrong'))
    def test_rehashed_invalid_metadata(self):
        for name,value in (('register.duty',1.1),('register.criticality',True),('history.major',-1.)):
            with self.subTest(name=name):self.rejected(lambda p:setattr(p.by_id()[name],'value',value))
    def test_valid_sparse_and_empty_roundtrip(self):
        for n in (0,1,4):
            self.a.readings=self.a.readings[:n]
            p=build_evidence(self.a,decision_cycle=39)
            self.assertEqual(evidence_from_dict(p.as_dict()),p)
    def test_integer_duty_roundtrip(self):
        self.a.duty_cycle=1;p=build_evidence(self.a,decision_cycle=39)
        self.assertEqual(validate_evidence(p),p)
    def test_precision_is_applied_before_severity(self):
        # Independent expected arithmetic: canonical 3/4 decimal quantization.
        self.a.readings=[Reading(self.a.asset_id,c,ch,start+slope*c,unit)
                        for ch,start,slope,unit in (('vibration_rms',5.123456,0.,'mm/s'),('bearing_temp',70.,.012345,'degC')) for c in range(6)]
        p=build_evidence(self.a,window=6,decision_cycle=5)
        self.assertEqual(p.by_id()['vibration_rms.level'].value,5.123)
        self.assertEqual(p.by_id()['bearing_temp.trend'].value,.0123)
        self.assertAlmostEqual(severity_from_facts(p),40*.0123+.4*5.123)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'run';self.f=generate_fleet(n_assets=1)
        self.fixtures={a.asset_id:[n.as_dict() for n in narrate(build_evidence(a,decision_cycle=self.f.decision_cycle),a,self.f,samples=4)] for a in self.f.assets}
        self.rows=run_pipeline(self.f,adapter='replay',fixtures=self.fixtures)
        save_run(self.f,self.rows,self.root,{},fixtures=self.fixtures)
    def revise(self,change,fixtures=None,remove=False):
        m=json.loads((self.root/'run_manifest.json').read_text())
        if remove:(self.root/'fixture_snapshot.json').unlink();m['fixtures_sha256']=None;m['files'].pop('fixture_snapshot.json')
        if fixtures is not None:
            (self.root/'fixture_snapshot.json').write_text(json.dumps(fixtures));m['fixtures_sha256']=digest(fixtures)
        change(m)
        m['run_id']=digest({k:v for k,v in m.items() if k not in ('run_id','manifest_sha256','files')})
        (self.root/'audit.jsonl').write_text(''.join(canonical_json(dict(r,run_id=m['run_id']))+'\n' for r in self.rows))
        m['files']={n:file_hash(self.root/n) for n in m['files']}
        m['manifest_sha256']=digest({k:v for k,v in m.items() if k!='manifest_sha256'})
        (self.root/'run_manifest.json').write_text(json.dumps(m))
    def test_no_reexecution_still_requires_fixture(self):
        self.revise(lambda m:None,remove=True)
        with self.assertRaises(ContractError):verify_run(self.root,False)
    def test_selected_fixture_must_match_saved_narratives(self):
        self.fixtures[self.f.assets[0].asset_id][0]['stated_confidence']=.123
        self.revise(lambda m:None,fixtures=self.fixtures)
        with self.assertRaises(ContractError):verify_run(self.root,False)
    def test_fixture_shortage_rejected_without_reexecution(self):
        self.fixtures[self.f.assets[0].asset_id]=[];self.revise(lambda m:None,fixtures=self.fixtures)
        with self.assertRaises(ContractError):verify_run(self.root,False)
    def test_reconstruction_label_must_match_adapter(self):
        self.revise(lambda m:m.update(reconstruction='saved_narratives_exact'))
        with self.assertRaises(ContractError):verify_run(self.root,False)
    def test_extra_unused_fixture_is_permitted(self):
        self.fixtures[self.f.assets[0].asset_id][-1]={'unused':'not consumed'}
        self.revise(lambda m:None,fixtures=self.fixtures)
        with patch('pdmguard.run_io._reconstruct',side_effect=AssertionError('must not reexecute')):
            self.assertEqual(verify_run(self.root,False)['checks']['adapter_snapshot'],'passed')
    def test_direct_baseline_consumes_no_fixture_samples(self):
        rows=run_pipeline(self.f,'P5',adapter='replay',fixtures={});root=self.root.parent/'direct'
        save_run(self.f,rows,root,{},fixtures={})
        self.assertTrue(verify_run(root,False)['valid'])
    def test_nonreplay_extraneous_fixture_rejected(self):
        self.rows=run_pipeline(self.f);self.root=self.root.parent/'template';save_run(self.f,self.rows,self.root,{})
        m=json.loads((self.root/'run_manifest.json').read_text());m['files']['fixture_snapshot.json']='pending';(self.root/'run_manifest.json').write_text(json.dumps(m))
        self.revise(lambda m:None,fixtures={})
        with self.assertRaises(ContractError):verify_run(self.root,False)


class AggregationTests(unittest.TestCase):
    def row(self,seed=1):return dict({k:1 for k in METRICS},fleet_seed=seed,pipeline='P4',bias='none')
    def test_duplicate_fleet_within_group_rejected(self):
        with self.assertRaises(ContractError):aggregate([self.row(),self.row()],('bias','pipeline'))
    def test_paired_seed_across_groups_is_valid(self):
        b=self.row();b['bias']='B3'
        self.assertEqual(len(aggregate([self.row(),b],('bias','pipeline'))),2)
    def test_missing_seed_rejected(self):
        r=self.row();r.pop('fleet_seed')
        with self.assertRaises(ContractError):aggregate([r],('bias','pipeline'))
    def test_nonfinite_and_boolean_metrics_rejected(self):
        for value in (float('nan'),float('inf'),True):
            r=self.row();r['cost']=value
            with self.subTest(value=value),self.assertRaises(ContractError):aggregate([r],('bias','pipeline'))
    def test_nullable_metric_counts_distinct_valid_fleets(self):
        a=self.row();b=self.row(2);b['pdi']=None
        s=aggregate([a,b],('bias','pipeline'))[0]
        self.assertEqual(s['cost_valid_seeds'],2);self.assertEqual(s['pdi_valid_seeds'],1)
        self.assertIsNone(s['pdi_ci_low'])
    def test_empty_and_malformed_groups_rejected(self):
        for rows,groups in (([],('bias',)),([self.row()],()),([self.row()],('bias','bias'))):
            with self.subTest(groups=groups),self.assertRaises(ContractError):aggregate(rows,groups)
