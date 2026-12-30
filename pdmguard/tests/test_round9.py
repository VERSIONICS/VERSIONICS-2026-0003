"""R9 independently recomputed mutations, boundary references and I/O faults."""
import copy,io,json,logging,math,tempfile,traceback,unittest
from contextlib import redirect_stdout,redirect_stderr
from decimal import Decimal,localcontext
from pathlib import Path
from unittest.mock import patch,Mock
from pdmguard import generate_fleet,run_pipeline,score_run,ContractError
from pdmguard.adapters import AdapterSession,AdapterResult,validate_metadata
from pdmguard.artifacts import verify_artifact
from pdmguard.benchmark import run_benchmark,aggregate
from pdmguard.cli import main,write_json,_rows_to_csv,_write_fleet
from pdmguard.evidence import build_evidence
from pdmguard.guard import compare_probability_distance
from pdmguard.metrics import validate_metrics
from pdmguard.outputs import atomic_write_text
from pdmguard.pipeline import budget_baseline
from pdmguard.records import validate_records
from pdmguard.run_io import file_hash,save_run,verify_run
from pdmguard.validation import digest
from pdmguard.tests.test_round8 import simple_fleet


def payload(e):
    return dict(asset_id=e['asset_id'],evidence_id=e['evidence_id'],hypothesis='',claims=[],recommendation='defer',stated_confidence=0.)


def rehash(root,kind):
    name=kind+'_manifest.json';m=json.loads((root/name).read_text())
    config=json.loads((root/('analysis_config.json' if kind=='analysis' else 'config.json')).read_text())
    m['configuration_sha256']=digest(config)
    m['files']={p:file_hash(root/p) for p in m['files']}
    m['manifest_sha256']=digest({k:v for k,v in m.items() if k!='manifest_sha256'})
    write_json(root/name,m)


class ExperimentBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.base=Path(cls.tmp.name)/'bench'
        run_benchmark(cls.base,seeds=[2001],n_assets=3)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def copy(self,t):
        import shutil
        root=Path(t)/'mutant';shutil.copytree(self.base,root);return root

    def test_valid_profile_and_nondefault_seed_and_size(self):
        self.assertTrue(verify_artifact(self.base,'benchmark')['valid'])

    def test_rehashed_config_each_field_rejected(self):
        for field,bad in [('evaluation_cost_ratio',2.),('samples',99),('narrative_seed',999),('threshold',80.),('adapter','live'),('window',3)]:
            with self.subTest(field=field),tempfile.TemporaryDirectory() as t:
                root=self.copy(t);c=json.loads((root/'config.json').read_text());c[field]=bad
                write_json(root/'config.json',c);rehash(root,'benchmark')
                with self.assertRaises(ContractError):verify_artifact(root,'benchmark')

    def test_fixed_inference_sensitivity_cannot_be_replaced_by_other_policy(self):
        with tempfile.TemporaryDirectory() as t:
            root=self.copy(t);rows=json.loads((root/'human_sensitivity.json').read_text())
            a=next(i for i,r in enumerate(rows) if r['pipeline']=='P4V2')
            other=next(r for r in rows if r['pipeline']=='P6')
            rows[a]=dict(other,pipeline='P4V2')
            write_json(root/'human_sensitivity.json',rows);_rows_to_csv(rows,root/'human_sensitivity.csv')
            groups=('pipeline','evaluation_cost_ratio','escalation_cost','human_false_negative_rate','human_false_positive_rate','human_capacity','queue_delay_cost')
            write_json(root/'human_sensitivity_summary.json',aggregate(rows,groups));rehash(root,'benchmark')
            with self.assertRaisesRegex(ContractError,'fixed inference'):verify_artifact(root,'benchmark')

    def test_input_manifest_failure_count_binding(self):
        with tempfile.TemporaryDirectory() as t:
            root=self.copy(t);rows=json.loads((root/'input_manifest.json').read_text());rows[0]['failures']+=1
            write_json(root/'input_manifest.json',rows);rehash(root,'benchmark')
            with self.assertRaisesRegex(ContractError,'inputs'):verify_artifact(root,'benchmark')

    def test_standard_grid_rejects_subsets_duplicates_and_reordering(self):
        with tempfile.TemporaryDirectory() as t,redirect_stdout(io.StringIO()):
            root=Path(t);_write_fleet(simple_fleet(),root/'fleet.json')
            main(['sweep',str(root/'fleet.json'),'-o',str(root/'sweep')])
            self.assertTrue(verify_artifact(root/'sweep','sweep')['valid'])
            original=json.loads((root/'sweep/config.json').read_text())
            for grid in ([0.],[],[0.]*21,list(reversed(original['abstain_below'])),[-1.]+original['abstain_below'][1:]):
                c=dict(original,abstain_below=grid);write_json(root/'sweep/config.json',c);rehash(root/'sweep','sweep')
                with self.assertRaisesRegex(ContractError,'grid'):verify_artifact(root/'sweep','sweep')


class AdapterAuditTests(unittest.TestCase):
    def setUp(self):
        self.f=simple_fleet();self.pack=build_evidence(self.f.assets[0],decision_cycle=5).as_dict()
    def session(self,**kw):return AdapterSession(lambda e,c:AdapterResult(payload(e),'request-id','resolved-model',.1),model_id='alias',prompt_version='p1',**kw)
    def test_model_alias_is_distinct_and_request_is_bound(self):
        s=self.session();n=s(self.pack,{'sample':0});m=n['adapter_metadata']
        self.assertEqual(m['requested_model_id'],'alias');self.assertEqual(m['responded_model_id'],'resolved-model')
        validate_metadata(m,evidence=self.pack,context={'sample':0})
        for field in ('context','requested_model_id','prompt_version','evidence_sha256'):
            bad=copy.deepcopy(m);bad['request'][field]={'sample':9} if field=='context' else 'changed'
            with self.subTest(field=field),self.assertRaises(ContractError):validate_metadata(bad,evidence=self.pack,context={'sample':0})
    def test_zero_request_hash_rejected_before_save(self):
        rows=run_pipeline(self.f,adapter='live',samples=1,live_fn=self.session())
        rows[0]['trace']['narratives'][0]['adapter_metadata']['request_sha256']='0'*64
        with tempfile.TemporaryDirectory() as t,self.assertRaises(ContractError):save_run(self.f,rows,t,{})
    def test_rehashed_request_mutation_rejected_by_both_saved_run_modes(self):
        from pdmguard.validation import canonical_json
        rows=run_pipeline(self.f,adapter='live',samples=1,live_fn=self.session())
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);save_run(self.f,rows,root,{})
            bad=copy.deepcopy(rows)
            for r in bad:
                for n in r['trace']['narratives']:n['adapter_metadata']['request_sha256']='0'*64
                for v in r['trace']['verifications']:
                    v['verified_narrative']['adapter_metadata']['request_sha256']='0'*64
                    v['narrative_id']=digest(v['verified_narrative'])
            m=json.loads((root/'run_manifest.json').read_text());m['records_sha256']=digest(bad)
            m['run_id']=digest({k:v for k,v in m.items() if k not in ('run_id','files','manifest_sha256')})
            (root/'audit.jsonl').write_text(''.join(canonical_json(dict(r,run_id=m['run_id']))+'\n' for r in bad))
            m['files']={k:file_hash(root/k) for k in m['files']};m['manifest_sha256']=digest({k:v for k,v in m.items() if k!='manifest_sha256'})
            write_json(root/'run_manifest.json',m)
            for mode in (False,True):
                with self.subTest(mode=mode),self.assertRaisesRegex(ContractError,'request_sha256'):verify_run(root,mode)

    def test_rehashed_context_cannot_move_to_another_sample(self):
        rows=run_pipeline(self.f,adapter='live',samples=1,live_fn=self.session())
        m=rows[0]['trace']['narratives'][0]['adapter_metadata'];m['request']['context']['sample']=9;m['request_sha256']=digest(m['request'])
        with self.assertRaises(ContractError):validate_records(rows,self.f)
    def test_provider_exception_is_absent_from_three_standard_log_views(self):
        marker='SYNTHETIC_R9_PRIVATE_MARKER'
        for exception in (RuntimeError(marker),TimeoutError(marker),ConnectionError(marker)):
            s=AdapterSession(Mock(side_effect=exception));stream=io.StringIO();logger=logging.getLogger('r9-safe');handler=logging.StreamHandler(stream);logger.addHandler(handler)
            try:
                try:s(self.pack,{})
                except ContractError as exc:
                    self.assertNotIn(marker,str(exc));self.assertNotIn(marker,traceback.format_exc());logger.exception('safe')
                self.assertNotIn(marker,stream.getvalue());self.assertNotIn(marker,json.dumps(s.audit_snapshot()))
            finally:logger.removeHandler(handler)
    def test_retry_ledger_and_idempotency_reconcile_unknown_billing(self):
        calls=[]
        def provider(e,c):
            calls.append(c)
            if len(calls)==1:raise TimeoutError('fixture')
            return AdapterResult(payload(e),billed_cost=.1)
        s=AdapterSession(provider,max_retries=1,max_cost=.5,cost_bound_per_call=.2)
        s(self.pack,{})
        a=s.audit_snapshot();self.assertEqual(a['calls'],2);self.assertEqual(a['reserved_cost'],.4)
        self.assertEqual(a['confirmed_billed_cost'],.1);self.assertEqual(a['unknown_billing_attempts'],1)
        self.assertEqual(calls[0]['idempotency_key'],calls[1]['idempotency_key'])
        with tempfile.TemporaryDirectory() as t:
            s.save_audit(Path(t)/'ledger.json');self.assertEqual(json.loads(Path(t,'ledger.json').read_text()),a)
        a['attempts'].clear();self.assertEqual(len(s.audit_snapshot()['attempts']),2)
    def test_session_deadline_prevents_next_call(self):
        now=[0.];s=self.session(max_elapsed_seconds=1.,clock=lambda:now[0]);s(self.pack,{})
        now[0]=2.
        with self.assertRaisesRegex(ContractError,'elapsed_budget'):s(self.pack,{})
        self.assertEqual(s.calls,1)
    def test_deadline_late_success_preserves_known_charge(self):
        now=[0.]
        def provider(e,c):now[0]=2.;return AdapterResult(payload(e),billed_cost=.1)
        s=AdapterSession(provider,max_elapsed_seconds=1.,clock=lambda:now[0])
        with self.assertRaisesRegex(ContractError,'transport'):s(self.pack,{})
        self.assertEqual(s.audit_snapshot()['unknown_billing_attempts'],0)
        self.assertEqual(s.audit_snapshot()['confirmed_billed_cost'],.1)
    def test_entire_fleet_preflight_precedes_calls_in_either_order(self):
        good=simple_fleet();bad=simple_fleet();bad.assets[0].asset_id='bad'
        for r in bad.assets[0].readings:
            r.asset_id='bad'
            if r.channel=='bearing_temp':r.value=-1e100 if r.cycle<3 else 1e100
        for assets in ([good.assets[0],bad.assets[0]],[bad.assets[0],good.assets[0]]):
            f=copy.deepcopy(good);f.assets=assets;s=self.session()
            with self.assertRaisesRegex(ContractError,'derived_severity'):run_pipeline(f,adapter='live',live_fn=s)
            self.assertEqual(s.calls,0);self.assertEqual(s.reserved_cost,0.)


class NumericAndPublicationTests(unittest.TestCase):
    def reference(self,a,b,r):
        with localcontext() as ctx:
            ctx.prec=1000
            q=lambda s:1/(1+((Decimal(13)-Decimal.from_float(float(s)))/Decimal('4.55')).exp())
            t=1/(1+Decimal.from_float(float(r)));x=abs(q(a)-t);y=abs(q(b)-t)
            return (x>y)-(x<y)
    def test_probability_distance_matches_independent_reference(self):
        for a,b,r in [(401.6,221.6,1e-20),(-401.6,-221.6,1e20),(12.,14.,1.),(0.,40.,10.),(3500.,3400.,5e-324),(12.,14.1,1.),(1.,2.,10.)]:
            self.assertEqual(compare_probability_distance(a,b,r),self.reference(a,b,r))
    def test_endpoint_budget_orders_true_distance_before_asset_id(self):
        f=simple_fleet(step=10.,ratio=1e-20);f.assets[0].asset_id='A_far'
        for r in f.assets[0].readings:r.asset_id='A_far'
        near=copy.deepcopy(f.assets[0]);near.asset_id='Z_near'
        for r in near.readings:
            r.asset_id='Z_near'
            if r.channel=='bearing_temp':r.value=60+5.5*r.cycle
        f.assets.append(near);rows=budget_baseline(run_pipeline(f,'P6'),1,'risk')
        self.assertEqual([r['asset_id'] for r in rows if r['escalated']],['Z_near'])
        self.assertEqual(rows[0]['trace']['budget']['ranking_rule'],'probability-distance-v2')
    def test_large_integer_counts_have_exact_conservation(self):
        n=10**12
        for delta in (-1,1):
            with self.assertRaises(ContractError):validate_metrics(dict(n_assets=n,escalations=n,escalated_failures=n-1,escalated_healthy=1+delta))
        validate_metrics(dict(n_assets=n,escalations=n,escalated_failures=n-1,escalated_healthy=1))
    def test_atomic_write_interrupt_preserves_original_and_removes_temp(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'fleet.json';p.write_bytes(b'original')
            real_open=__import__('os').fdopen
            class Broken:
                def __init__(self,*a,**kw):self.f=real_open(*a,**kw)
                def __enter__(self):return self
                def write(self,text):self.f.write(text[:10]);raise KeyboardInterrupt()
                def __exit__(self,*a):self.f.close()
            with patch('pdmguard.outputs.os.fdopen',Broken),self.assertRaises(KeyboardInterrupt):atomic_write_text(p,'changed content')
            self.assertEqual(p.read_bytes(),b'original');self.assertEqual(list(Path(t).iterdir()),[p])
    def test_flush_and_close_faults_preserve_original(self):
        for stage in ('flush','close'):
            with self.subTest(stage=stage),tempfile.TemporaryDirectory() as t:
                p=Path(t)/'out';p.write_text('original');real_open=__import__('os').fdopen
                class Broken:
                    def __init__(self,*a,**kw):self.f=real_open(*a,**kw)
                    def __enter__(self):return self
                    def write(self,text):return self.f.write(text)
                    def flush(self):
                        if stage=='flush':raise OSError('fixture')
                        self.f.flush()
                    def __exit__(self,*a):
                        self.f.close()
                        if stage=='close':raise OSError('fixture')
                with patch('pdmguard.outputs.os.fdopen',Broken),self.assertRaises(OSError):atomic_write_text(p,'changed')
                self.assertEqual(p.read_text(),'original');self.assertEqual(list(Path(t).iterdir()),[p])

    def test_replace_failure_and_serialization_failure_preserve_old_bytes(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'out';p.write_text('original')
            with patch('pdmguard.outputs.os.replace',side_effect=OSError('fixture')),self.assertRaises(OSError):write_json(p,{'complete':True})
            with self.assertRaises(ValueError):write_json(p,{'bad':float('nan')})
            self.assertEqual(p.read_text(),'original');self.assertEqual(list(Path(t).iterdir()),[p])
    def test_generate_cancellation_message_matches_preserved_destination(self):
        with tempfile.TemporaryDirectory() as t,redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()) as err:
            p=Path(t)/'fleet';p.write_text('original')
            with patch('pdmguard.outputs.os.replace',side_effect=KeyboardInterrupt()):
                self.assertEqual(main(['generate','--assets','1','-o',str(p),'--overwrite']),130)
            self.assertEqual(p.read_text(),'original');self.assertIn('previous file is preserved',err.getvalue())
