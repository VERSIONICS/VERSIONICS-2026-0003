"""Boundary regressions from the independent 1.3.0 audit."""
import copy
import csv
import json
import math
import tempfile
import unittest
from decimal import Decimal,localcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from pdmguard import cli
from pdmguard.guard import severity_probability,act_threshold
from pdmguard.pipeline import (run_pipeline,score_run,budget_baseline,
                               fixed_threshold_variant,PipelineConfig)
from pdmguard.run_io import save_run,verify_run,file_hash
from pdmguard.synth import generate_fleet
from pdmguard.validation import ContractError,digest,parse_json,load_jsonl


class ScorePolicyTests(unittest.TestCase):
    def setUp(self):
        self.fleet=generate_fleet(n_assets=2,cycles=12)
        self.rows=run_pipeline(self.fleet,'P5')

    def test_wrong_existing_policy_label_rejected(self):
        with self.assertRaisesRegex(ContractError,'score.pipeline'):
            score_run(self.rows,self.fleet,'P6')

    def test_invalid_or_empty_policy_label_rejected(self):
        for label in (None,False,1,'',[],{}):
            with self.subTest(label=label),self.assertRaises(ContractError):
                score_run(self.rows,self.fleet,label)

    def test_named_pipeline_labels_match_execution(self):
        for policy in ('P1','P2','P3','P4','P5','P6','A1','A2','HUMAN'):
            with self.subTest(policy=policy):
                self.assertEqual(score_run(run_pipeline(self.fleet,policy),self.fleet,policy).pipeline,policy)

    def test_budget_policies_have_their_own_labels(self):
        original=run_pipeline(self.fleet,'P6')
        for method in ('risk','random'):
            rows=budget_baseline(original,1,method)
            self.assertEqual(score_run(rows,self.fleet,method.upper()).pipeline,method.upper())
            for label in ('P6','P4','RANDOM' if method=='risk' else 'RISK'):
                with self.subTest(method=method,label=label),self.assertRaises(ContractError):
                    score_run(rows,self.fleet,label)

    def test_explicit_threshold_variant_keeps_p5_label(self):
        rows=fixed_threshold_variant(self.rows,20.)
        self.assertEqual(score_run(rows,self.fleet,'P5').pipeline,'P5')

    def test_custom_execution_label_is_preserved(self):
        rows=run_pipeline(self.fleet,pipeline='LOCAL',config=PipelineConfig(False,True,False,False))
        self.assertEqual(score_run(rows,self.fleet,'LOCAL').pipeline,'LOCAL')
        with self.assertRaises(ContractError):score_run(rows,self.fleet,'P3')

    def test_evaluation_relabeling_and_repricing_still_valid(self):
        evaluation=copy.deepcopy(self.fleet)
        for asset in evaluation.assets:asset.needs_maintenance=not asset.needs_maintenance
        self.assertEqual(score_run(self.rows,evaluation,'P5',evaluation_cost_ratio=2.).evaluation_cost_ratio,2.)


class StrictAuditJsonTests(unittest.TestCase):
    def setUp(self):
        self.fleet=generate_fleet(n_assets=1,cycles=12)
        self.rows=run_pipeline(self.fleet,'P5')

    def mutate(self,edit,valid=False,reexecute=True):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);save_run(self.fleet,self.rows,root,{})
            path=root/'audit.jsonl';path.write_text(edit(path.read_text()),encoding='utf-8')
            m=json.loads((root/'run_manifest.json').read_text())
            m['files']['audit.jsonl']=file_hash(path)
            m['manifest_sha256']=digest({k:v for k,v in m.items() if k!='manifest_sha256'})
            cli.write_json(root/'run_manifest.json',m)
            if valid:self.assertTrue(verify_run(root,reexecute)['valid'])
            else:
                with self.assertRaises(ContractError):verify_run(root,reexecute)

    def test_duplicate_root_key_after_rehash_rejected(self):
        self.mutate(lambda text:'{"decision":"wrong",'+text[1:])

    def test_duplicate_nested_key_after_rehash_rejected(self):
        self.mutate(lambda text:text.replace('"execution":{','"execution":{"pipeline":"wrong",',1))

    def test_duplicate_check_not_disabled_by_no_reexecution(self):
        self.mutate(lambda text:'{"decision":"wrong",'+text[1:],reexecute=False)

    def test_nonfinite_and_overflowed_json_numbers_rejected(self):
        for token in ('NaN','Infinity','-Infinity','1e999'):
            with self.subTest(token=token),self.assertRaises(ContractError):
                parse_json('{"nested":{"value":'+token+'}}')

    def test_blank_line_or_non_object_rejected(self):
        for text in ('\n','[]\n','null\n','1\n',''):
            with self.subTest(text=text),tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'audit.jsonl';path.write_text(text)
                with self.assertRaises(ContractError):load_jsonl(path)

    def test_trailing_json_or_invalid_syntax_has_location(self):
        for text in ('{} {}','{"value":}'):
            with self.subTest(text=text),self.assertRaisesRegex(ContractError,'line 1'):
                parse_json(text,'audit.jsonl:line 1')

    def test_whitespace_and_crlf_remain_accepted(self):
        self.mutate(lambda text:'  '+text.strip()+' \r\n',valid=True)

    def test_old_run_schema_is_explicitly_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);save_run(self.fleet,self.rows,root,{})
            path=root/'run_manifest.json';m=json.loads(path.read_text());m['schema_version']='1.3'
            cli.write_json(path,m)
            with self.assertRaisesRegex(ContractError,'recorded release'):verify_run(root)


class SweepPublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.fleet=generate_fleet(n_assets=2,cycles=12)
        self.input=self.root/'fleet.json';cli.write_json(self.input,self.fleet.as_dict())
        self.output=self.root/'sweep'
        self.args=SimpleNamespace(fleet=str(self.input),out=str(self.output),samples=3,narrative_seed=0)

    def test_existing_results_refused_before_reading_or_inference(self):
        self.output.mkdir();old=self.output/'coverage_risk.csv';old.write_text('retain\n')
        with patch.object(cli,'_read_fleet') as read,patch.object(cli,'run_pipeline') as run:
            with self.assertRaises(ContractError):cli.cmd_sweep(self.args)
            read.assert_not_called();run.assert_not_called()
        self.assertEqual(old.read_text(),'retain\n')

    def test_failure_during_inference_leaves_no_partial_directory(self):
        original=cli.run_pipeline
        def failure(*args,**kwargs):
            if kwargs['abstain_below']>=.2:raise ContractError('controlled inference failure')
            return original(*args,**kwargs)
        with patch.object(cli,'run_pipeline',side_effect=failure):
            with self.assertRaises(ContractError):cli.cmd_sweep(self.args)
        self.assertFalse(self.output.exists());self.assertFalse(list(self.root.glob('.sweep-*')))
        self.assertEqual(cli.cmd_sweep(self.args),0)

    def test_csv_write_failure_leaves_empty_target_untouched(self):
        self.output.mkdir()
        def failure(rows,path):
            Path(path).write_text('partial');raise OSError('controlled write failure')
        with patch.object(cli,'_rows_to_csv',side_effect=failure):
            with self.assertRaises(OSError):cli.cmd_sweep(self.args)
        self.assertEqual(list(self.output.iterdir()),[])
        self.assertFalse(list(self.root.glob('.sweep-*')))

    def test_manifest_write_failure_does_not_publish(self):
        original=cli.write_json
        def failure(path,value):
            if Path(path).name=='sweep_manifest.json':raise OSError('controlled manifest failure')
            return original(path,value)
        with patch.object(cli,'write_json',side_effect=failure):
            with self.assertRaises(OSError):cli.cmd_sweep(self.args)
        self.assertFalse(self.output.exists());self.assertFalse(list(self.root.glob('.sweep-*')))

    def test_success_binds_input_configuration_and_twenty_one_rows(self):
        self.assertEqual(cli.cmd_sweep(self.args),0)
        manifest=json.loads((self.output/'sweep_manifest.json').read_text())
        self.assertEqual(manifest['manifest_sha256'],digest({k:v for k,v in manifest.items() if k!='manifest_sha256'}))
        self.assertEqual(manifest['files'],{p.name:file_hash(p) for p in self.output.iterdir() if p.name!='sweep_manifest.json'})
        self.assertEqual(manifest['input_sha256'],digest(self.fleet.as_dict()))
        config=json.loads((self.output/'config.json').read_text())
        self.assertEqual(manifest['configuration_sha256'],digest(config))
        self.assertEqual(config['execution']['pipeline'],'P4V2')
        self.assertEqual(config['abstain_below'],[i*.05 for i in range(21)])
        with (self.output/'coverage_risk.csv').open() as fh:rows=list(csv.DictReader(fh))
        self.assertEqual(len(rows),21);self.assertEqual(float(rows[-1]['abstain_below']),1.)
        self.assertEqual(float(rows[-1]['coverage']),0.);self.assertEqual(rows[-1]['selective_error'],'')
        self.assertEqual(manifest['n_rows'],21);self.assertEqual(manifest['status'],'complete')

    def test_symlink_output_refused(self):
        real=self.root/'real';real.mkdir()
        self.output.symlink_to(real,target_is_directory=True)
        with self.assertRaises(ContractError):cli.cmd_sweep(self.args)
        self.assertEqual(list(real.iterdir()),[])


class LogisticTailTests(unittest.TestCase):
    def test_audit_counterexample_uses_logistic_tail(self):
        q=severity_probability(-1000.)
        expected=math.exp((-1000.-13.)/(.35*13.))
        self.assertAlmostEqual(q/expected,1.,places=14)
        self.assertLess(q,act_threshold(1e20))

    def test_nonclipped_positive_tail(self):
        self.assertEqual(severity_probability(1000.),1.)

    def test_negative_tail_matches_independent_decimal_reference(self):
        for severity in (-150.,-300.,-1000.,-3000.):
            with self.subTest(severity=severity),localcontext() as ctx:
                ctx.prec=80
                # Same represented 0.35*13 scale; reference uses decimal exp.
                margin=(Decimal.from_float(severity)-Decimal(13))/Decimal.from_float(.35*13.)
                expected=float(margin.exp()/(1+margin.exp()))
                self.assertTrue(math.isclose(severity_probability(severity),expected,rel_tol=1e-12,abs_tol=0.))

    def test_ordinary_range_arithmetic_is_unchanged(self):
        for severity in (-100.,0.,5.,13.,20.,60.,120.):
            old=1/(1+math.exp(-max(-30.,min(30.,(severity-13.)/(.35*13.)))))
            self.assertEqual(severity_probability(severity),old)

    def test_numeric_extremes_and_subnormal_scale_stay_finite(self):
        for severity in (-1e100,-1.,0.,5e-324,1.,1e100):
            for scale in (5e-324,13.,1e100):
                with self.subTest(severity=severity,scale=scale):
                    q=severity_probability(severity,scale)
                    self.assertTrue(math.isfinite(q));self.assertGreaterEqual(q,0.);self.assertLessEqual(q,1.)

    def test_monotonic_across_former_clipping_boundary(self):
        severities=[13.+4.55*m for m in (-32.,-31.,-30.0001,-30.,-29.9999,-29.,0.)]
        q=[severity_probability(s) for s in severities]
        self.assertTrue(all(a<b for a,b in zip(q,q[1:])))

    def test_extreme_fleet_decision_and_saved_run_follow_formula(self):
        fleet=generate_fleet(n_assets=1,cycles=12);fleet.policy_cost_ratio=1e20
        for reading in fleet.assets[0].readings:
            reading.value={'bearing_temp':-25.*reading.cycle,'vibration_rms':0.,'oil_pressure':2.5}[reading.channel]
        row=run_pipeline(fleet,'P6')[0]
        self.assertEqual(row['priority'],-1000.);self.assertEqual(row['decision'],'defer')
        with tempfile.TemporaryDirectory() as directory:
            save_run(fleet,[row],directory,{},score=score_run([row],fleet,'P6'))
            self.assertTrue(verify_run(directory)['valid'])


if __name__=='__main__':unittest.main()
