"""Seventh audit: policy names, executing source identity and stable costs."""
import copy,io,json,math,tempfile,unittest
from contextlib import redirect_stderr,redirect_stdout
from pathlib import Path
from unittest.mock import patch
from pdmguard import generate_fleet,run_pipeline,score_run,PipelineConfig,ContractError
from pdmguard.pipeline import CONFIGS
from pdmguard.records import validate_records
from pdmguard.run_io import save_run,verify_run,file_hash,source_hash
from pdmguard.validation import digest,canonical_json
from pdmguard.cli import main

def rewrite_header(root,field,value):
    m=json.loads((root/'run_manifest.json').read_text());m[field]=value
    m['run_id']=digest({k:v for k,v in m.items() if k not in ('run_id','files','manifest_sha256')})
    rows=[json.loads(line) for line in (root/'audit.jsonl').read_text().splitlines()]
    for row in rows:row['run_id']=m['run_id']
    (root/'audit.jsonl').write_text(''.join(canonical_json(r)+'\n' for r in rows))
    m['files']={n:file_hash(root/n) for n in m['files']}
    m['manifest_sha256']=digest({k:v for k,v in m.items() if k!='manifest_sha256'})
    (root/'run_manifest.json').write_text(json.dumps(m))


class PolicyIdentityTests(unittest.TestCase):
    def setUp(self):self.f=generate_fleet(n_assets=2)

    def test_default_is_versioned_P4V2(self):
        self.assertEqual(run_pipeline(self.f),run_pipeline(self.f,'P4V2'))

    def test_implicit_custom_receives_CUSTOM(self):
        rows=run_pipeline(self.f,config=CONFIGS['P1'])
        self.assertEqual(score_run(rows,self.f,'CUSTOM').pipeline,'CUSTOM')
        self.assertEqual(rows[0]['trace']['config'],dict(grounding=False,verification=False,cost_sensitive=False,escalation=False))

    def test_explicit_custom_name_retained(self):
        rows=run_pipeline(self.f,'LOCAL',config=CONFIGS['P1'])
        self.assertEqual(score_run(rows,self.f,'LOCAL').pipeline,'LOCAL')
        with self.assertRaises(ContractError):score_run(rows,self.f,'P1')

    def test_matching_named_presets_remain_allowed(self):
        for name,config in CONFIGS.items():
            with self.subTest(name=name):
                explicit=run_pipeline(self.f,name,config=config)
                default=run_pipeline(self.f,name)
                self.assertEqual([r['decision'] for r in explicit],[r['decision'] for r in default])
                self.assertEqual(score_run(explicit,self.f,name),score_run(default,self.f,name))

    def test_mismatching_named_presets_rejected(self):
        for name,config in CONFIGS.items():
            wrong=PipelineConfig(not config.grounding,config.verification,config.cost_sensitive,config.escalation)
            with self.subTest(name=name),self.assertRaises(ContractError):run_pipeline(self.f,name,config=wrong)

    def test_direct_baseline_names_reserved(self):
        for name in ('P5','P6','HUMAN'):
            with self.subTest(name=name),self.assertRaises(ContractError):run_pipeline(self.f,name,config=CONFIGS['P1'])

    def test_transform_names_reserved(self):
        for name in ('RISK','RANDOM'):
            with self.subTest(name=name),self.assertRaises(ContractError):run_pipeline(self.f,name,config=CONFIGS['P1'])

    def test_bad_config_dict_is_contract_error(self):
        with self.assertRaises(ContractError):run_pipeline(self.f,config={'unexpected':True})

    def test_reconstruction_rejects_renamed_custom_execution(self):
        rows=run_pipeline(self.f,'LOCAL',config=CONFIGS['P1'])
        for row in rows:row['trace']['execution']['pipeline']='P5'
        with self.assertRaises(ContractError):validate_records(rows)


class SoftwareIdentityTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name)/'run';self.f=generate_fleet(n_assets=2)
        self.rows=run_pipeline(self.f,'P5');save_run(self.f,self.rows,self.root,{})

    def test_roundtrip_reports_current_core_identity(self):
        for option in (False,True):
            self.assertEqual(verify_run(self.root,option)['checks']['software_identity'],'version_and_core_sources_match')
        self.assertEqual(json.loads((self.root/'run_manifest.json').read_text())['source_hash'],source_hash())

    def test_rehashed_false_version_rejected_in_both_modes(self):
        rewrite_header(self.root,'software_version','999.0.0')
        for option in (False,True):
            with self.subTest(reexecute=option),self.assertRaisesRegex(ContractError,'software_version'):verify_run(self.root,option)

    def test_rehashed_false_source_rejected_in_both_modes(self):
        rewrite_header(self.root,'source_hash','0'*64)
        for option in (False,True):
            with self.subTest(reexecute=option),self.assertRaisesRegex(ContractError,'source_hash'):verify_run(self.root,option)

    def test_changed_installed_source_rejected(self):
        with patch('pdmguard.run_io.source_hash',return_value='f'*64),self.assertRaisesRegex(ContractError,'source_hash'):verify_run(self.root,False)

    def test_reexecute_requires_boolean(self):
        for value in (0,1,'false',None):
            with self.subTest(value=value),self.assertRaisesRegex(ContractError,'reexecute'):verify_run(self.root,value)

    def test_live_checks_identity_without_regeneration(self):
        def live(pack,context):return dict(asset_id=pack['asset_id'],evidence_id=pack['evidence_id'],hypothesis='',claims=[],recommendation='defer',stated_confidence=.5)
        rows=run_pipeline(self.f,adapter='live',live_fn=live);out=self.root.parent/'live'
        save_run(self.f,rows,out,{})
        with patch('pdmguard.run_io._reconstruct',side_effect=AssertionError('no live generation')):
            for option in (False,True):self.assertTrue(verify_run(out,option)['valid'])

    def test_replay_checks_identity_and_saved_narratives(self):
        rows=run_pipeline(self.f);fixtures={r['asset_id']:r['trace']['narratives'] for r in rows}
        replay=run_pipeline(self.f,adapter='replay',fixtures=fixtures);out=self.root.parent/'replay'
        save_run(self.f,replay,out,{},fixtures)
        for option in (False,True):self.assertTrue(verify_run(out,option)['valid'])

    def test_cli_reports_identity_mismatch_as_validation_error(self):
        rewrite_header(self.root,'software_version','999.0.0')
        err=io.StringIO()
        with redirect_stderr(err),redirect_stdout(io.StringIO()):status=main(['verify-run',str(self.root)])
        self.assertEqual(status,2);self.assertIn('software_version',err.getvalue());self.assertNotIn('Traceback',err.getvalue())


class StableCostTests(unittest.TestCase):
    def setUp(self):
        self.f=generate_fleet(n_assets=12);rows=run_pipeline(self.f,'P5')
        acts=[r['asset_id'] for r in rows if r['decision']=='act'][:2]
        defer=next(r['asset_id'] for r in rows if r['decision']=='defer')
        self.assertEqual(len(acts),2)
        self.f.assets=[copy.deepcopy(self.f.by_id()[aid]) for aid in (defer,*acts)]
        self.f.generation['n_assets']=3
        for a in self.f.assets:a.needs_maintenance=a.asset_id==defer
        self.rows=run_pipeline(self.f,'P5')

    def test_small_charges_survive_large_missed_failure_cost(self):
        s=score_run(self.rows,self.f,'P5',evaluation_cost_ratio=1e16)
        self.assertEqual(s.false_alarms,2);self.assertEqual(s.misses,1)
        self.assertEqual(s.cost,float(10**16+2))

    def test_record_permutation_preserves_entire_score(self):
        a=score_run(self.rows,self.f,'P5',evaluation_cost_ratio=1e16)
        b=score_run(self.rows[::-1],self.f,'P5',evaluation_cost_ratio=1e16)
        self.assertEqual(a,b)

    def test_human_cost_and_queue_use_consistent_counts(self):
        rows=run_pipeline(self.f,'HUMAN')
        kw=dict(evaluation_cost_ratio=10.,escalation_cost=.1,human_false_negative_rate=.1,human_false_positive_rate=.2,human_capacity=1,queue_delay_cost=.3)
        a=score_run(rows,self.f,'HUMAN',**kw);b=score_run(rows[::-1],self.f,'HUMAN',**kw)
        self.assertEqual(a,b);self.assertEqual(a.queued_cases,2)
        self.assertEqual(a.cost,math.fsum((3*.1,1*10.*.1,2*.2,2*.3)))

    def test_perfect_human_and_zero_queue_cost_unchanged(self):
        rows=run_pipeline(self.f,'HUMAN');s=score_run(rows,self.f,'HUMAN')
        self.assertEqual(s.cost,.75);self.assertEqual(s.queued_cases,0)

    def test_large_cost_roundtrip_reconstructs(self):
        score=score_run(self.rows,self.f,'P5',evaluation_cost_ratio=1e16)
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/'run';save_run(self.f,self.rows,root,{},score=score)
            self.assertEqual(verify_run(root)['checks']['score_consistency'],'passed')
