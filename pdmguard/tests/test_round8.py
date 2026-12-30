"""R8 independent references, metamorphic contracts and publication boundaries."""
import copy,io,json,math,tempfile,unittest
from decimal import Decimal,localcontext
from pathlib import Path
from dataclasses import FrozenInstanceError
from contextlib import redirect_stderr,redirect_stdout
from unittest.mock import patch
from pdmguard import generate_fleet,run_pipeline,score_run,prepare_scoring,ContractError
from pdmguard.synth import Asset,Reading,Fleet
from pdmguard.guard import gate,verify_narrative,cost_action,severity_probability,act_threshold
from pdmguard.evidence import build_evidence,Claim,Narrative,REQUIRED_FACTS
from pdmguard.pipeline import RunScore,PreparedEvaluation
from pdmguard.metrics import SCORE_FIELDS,COUNTS,RATES,normalized_score
from pdmguard.records import validate_records
from pdmguard.run_io import save_run,verify_run,file_hash
from pdmguard.validation import digest,canonical_json,validate_fleet
from pdmguard.benchmark import aggregate,METRICS,run_benchmark
from pdmguard.artifacts import verify_artifact
from pdmguard.adapters import AdapterSession,AdapterResult
from pdmguard.cli import main,_write_fleet


def simple_fleet(step=1.,ratio=10.):
    a=Asset('audit-asset','pump','site','low',.5,failure_mode='bearing_wear',
            cycles_to_failure=2,needs_maintenance=True,urgency=500.)
    a.readings=[Reading(a.asset_id,i,ch,v,u) for i in range(6) for ch,v,u in
                [('vibration_rms',4.,'mm/s'),('bearing_temp',60+step*i,'degC')]]
    return Fleet([a],5,cost_ratio=10.,policy_cost_ratio=ratio)


def samples(f):
    pack=build_evidence(f.assets[0],decision_cycle=f.decision_cycle)
    claims=[Claim(x.text,x.channel,x.kind,x.value,x.unit,x.fid) for x in pack.facts if x.fid in REQUIRED_FACTS]
    full=Narrative(pack.asset_id,'',claims,'act',.5,'replay',pack.evidence_id)
    empty=Narrative(pack.asset_id,'',[],'defer',.5,'replay',pack.evidence_id)
    return pack,full,empty


def decision(pack,ns,ratio=10.,**kw):
    return gate(ns,[verify_narrative(n,pack) for n in ns],pack,ratio,**kw)


def rehash_score(root,score):
    m=json.loads((root/'run_manifest.json').read_text());m['score_sha256']=digest(score)
    m['run_id']=digest({k:v for k,v in m.items() if k not in ('run_id','files','manifest_sha256')})
    rows=[json.loads(line) for line in (root/'audit.jsonl').read_text().splitlines()]
    for r in rows:r['run_id']=m['run_id']
    (root/'audit.jsonl').write_text(''.join(canonical_json(r)+'\n' for r in rows))
    (root/'score.json').write_text(json.dumps(score))
    m['files']={name:file_hash(root/name) for name in m['files']}
    m['manifest_sha256']=digest({k:v for k,v in m.items() if k!='manifest_sha256'})
    (root/'run_manifest.json').write_text(json.dumps(m))


class AuthorizationTests(unittest.TestCase):
    def setUp(self):self.pack,self.full,self.empty=samples(simple_fleet())

    def test_appending_incomplete_samples_cannot_increase_authority(self):
        for confidence in (0.,.5,1.):
            self.full.stated_confidence=confidence;previous=math.inf;abstained=False
            for n in (1,2,3,10):
                g=decision(self.pack,[self.full]+[self.empty]*(n-1))
                self.assertLessEqual(g.confidence,previous);previous=g.confidence
                if abstained:self.assertEqual(g.decision,'abstain')
                abstained=g.escalated
                self.assertEqual(g.supporting_samples,1);self.assertEqual(g.agreement,1/n)

    def test_legacy_counterexample_is_explicitly_retained(self):
        a=decision(self.pack,[self.full,self.empty],gate_rule='majority-v1')
        b=decision(self.pack,[self.full,self.empty,self.empty],gate_rule='majority-v1')
        self.assertEqual(a.decision,'abstain');self.assertEqual(b.decision,'act')
        self.assertGreater(b.confidence,a.confidence)

    def test_incomplete_primary_cannot_be_rescued_by_complete_duplicates(self):
        g=decision(self.pack,[self.empty]+[self.full]*9)
        self.assertEqual(g.confidence,0);self.assertEqual(g.decision,'abstain')

    def test_complete_duplicates_are_not_independent_evidence(self):
        a=decision(self.pack,[self.full]);b=decision(self.pack,[self.full]*10)
        self.assertEqual(a.confidence,b.confidence);self.assertEqual(b.complete_fraction,1)

    def test_support_tracks_actual_cost_action_not_fixed_vote(self):
        pack,full,_=samples(simple_fleet(step=.1))
        self.assertLess(verify_narrative(full,pack).decision_severity,13.)
        self.assertEqual(decision(pack,[full]).candidate_action,'act')
        self.assertEqual(decision(pack,[full],ratio=None).candidate_action,'defer')

    def test_saved_comparison_is_exact_at_adjacent_thresholds(self):
        ns=[self.full,self.empty];c=decision(self.pack,ns).confidence
        for cutoff in (math.nextafter(c,0.),c,math.nextafter(c,1.)):
            g=decision(self.pack,ns,abstain_below=cutoff)
            self.assertEqual(g.escalated,c<cutoff)
            self.assertEqual(g.comparison_margin,c-cutoff)
            self.assertEqual(json.loads(json.dumps(g.as_dict()))['confidence'],c)

    def test_original_rounded_counterexample_keeps_subthreshold_precision(self):
        self.full.stated_confidence=(.72-1e-10-.85*.775)/(.15*.775)
        g=decision(self.pack,[self.full,self.empty])
        self.assertLess(g.confidence,.72);self.assertEqual(round(g.confidence,8),.72)
        self.assertEqual(g.decision,'abstain')


class NumericalTests(unittest.TestCase):
    def reference(self,s,r):
        with localcontext() as ctx:
            ctx.prec=180
            s=Decimal.from_float(float(s));r=Decimal.from_float(float(r))
            # Independent original logistic comparison, not cost_action.
            q=1/(1+((Decimal(13)-s)/Decimal('4.55')).exp())
            return 'act' if q>1/(1+r) else 'defer'

    def test_high_precision_original_formula_in_both_tails(self):
        for s,r in [(401.6,1e-20),(-401.6,1e100),(0.,1e-100),(500.,1e-40),(-100.,1e40),(13.,1.),(12.,1.),(14.,1.)]:
            with self.subTest(s=s,r=r):self.assertEqual(cost_action(s,r),self.reference(s,r))

    def test_equality_and_adjacent_float_semantics(self):
        for s in (math.nextafter(13.,0.),13.,math.nextafter(13.,math.inf)):
            self.assertEqual(cost_action(s,1.),'act' if s>13 else 'defer')
            self.assertEqual(cost_action(s,None),cost_action(s,1.))

    def test_near_nonsymmetric_boundary_matches_high_precision(self):
        for r in (1e-20,.1,2.,10.,1e100):
            boundary=13-4.55*math.log(r)
            for s in (math.nextafter(boundary,-math.inf),boundary,math.nextafter(boundary,math.inf)):
                with self.subTest(r=r,s=s):self.assertEqual(cost_action(s,r),self.reference(s,r))

    def test_saturation_run_and_gate_share_rule_and_roundtrip(self):
        f=simple_fleet(step=10.,ratio=1e-20);rows=run_pipeline(f,'P6')
        self.assertEqual(rows[0]['decision'],'act');self.assertEqual(rows[0]['threshold'],1.)
        pack,full,_=samples(f);g=decision(pack,[full],ratio=1e-20)
        self.assertEqual(g.decision,'act');self.assertEqual(g.score,1.)
        with tempfile.TemporaryDirectory() as t:
            save_run(f,rows,t,{},score=score_run(rows,f,'P6'));self.assertTrue(verify_run(t)['valid'])

    def test_subnormal_positive_ratio_and_scale_remain_defined(self):
        self.assertEqual(cost_action(4000.,5e-324),'act')
        self.assertEqual(cost_action(0.,1.,5e-324),'defer')
        self.assertEqual(cost_action(5e-324,1.,5e-324),'defer')

    def test_out_of_domain_derived_severity_fails_during_inference(self):
        f=simple_fleet()
        for r in f.assets[0].readings:
            if r.channel=='bearing_temp':r.value=-1e100 if r.cycle<3 else 1e100
        validate_fleet(f)
        for policy in ('P5','P6','P4','P4V2'):
            with self.subTest(policy=policy),self.assertRaisesRegex(ContractError,'derived_severity'):run_pipeline(f,policy)

    def test_successful_outputs_are_valid_and_archivable_across_numeric_scales(self):
        for step in (-1e90,-.1,0.,.1,1e90):
            f=simple_fleet(step)
            for policy in ('P5','P6','P4V2'):
                with self.subTest(step=step,policy=policy):
                    rows=run_pipeline(f,policy);validate_records(rows,f)
                    with tempfile.TemporaryDirectory() as t:
                        save_run(f,rows,t,{},score=score_run(rows,f,policy));self.assertTrue(verify_run(t)['valid'])


class ScoreDomainTests(unittest.TestCase):
    def setUp(self):
        self.f=simple_fleet();self.rows=run_pipeline(self.f,'P5');self.good=score_run(self.rows,self.f,'P5').as_dict()

    def test_every_numeric_score_field_rejects_bool(self):
        for k,v in self.good.items():
            if k in ('pipeline','bias'):continue
            for bad in (False,True):
                values=dict(self.good);values[k]=bad
                with self.subTest(field=k,value=bad),self.assertRaises(ContractError):RunScore(values)

    def test_mutated_runscore_cannot_bypass_save_validation(self):
        for field in ('n_assets','cost','dcr','false_alarms','misses','escalations','dfr'):
            s=RunScore(self.good);s.values[field]=bool(s.values[field])
            with tempfile.TemporaryDirectory() as t,self.assertRaisesRegex(ContractError,'score.'+field):save_run(self.f,self.rows,t,{},score=s)

    def test_rehashed_boolean_score_rejected_by_both_verification_modes(self):
        for field in ('n_assets','cost','dcr','false_alarms','misses','escalations','dfr'):
            with self.subTest(field=field),tempfile.TemporaryDirectory() as t:
                root=Path(t);save_run(self.f,self.rows,root,{},score=RunScore(self.good))
                bad=dict(self.good);bad[field]=bool(bad[field]);rehash_score(root,bad)
                for mode in (False,True):
                    with self.assertRaisesRegex(ContractError,'score.'+field):verify_run(root,mode)

    def test_valid_zeros_null_and_real_integer_representations(self):
        raw=dict(self.good);raw['cost']=0;raw['dcr']=0
        self.assertEqual(normalized_score(raw),normalized_score(self.good))
        h=score_run(run_pipeline(self.f,'HUMAN'),self.f,'HUMAN')
        self.assertIsNone(h.selective_error)
        with tempfile.TemporaryDirectory() as t:
            save_run(self.f,self.rows,t,{});self.assertTrue(verify_run(t)['valid'])

    def test_invalid_raw_domains_rejected_individually(self):
        for field,value in [('cost',-1),('coverage',1.2),('selective_error',1.3),('dfr',-.2),('chr_input',2),('pdi',3),('false_alarms',-1),('misses',.5),('cost',None)]:
            row=dict(self.good,fleet_seed=1);row[field]=value
            with self.subTest(field=field),self.assertRaises(ContractError):aggregate([row],('bias','pipeline'))

    def test_raw_boundaries_and_optional_denominators(self):
        row=dict({k:0 for k in METRICS},fleet_seed=1,bias='none',pipeline='P5')
        row.update(coverage=1,pdi=2,selective_error=None,chr_input=None,chr_output=None)
        self.assertEqual(aggregate([row],('bias','pipeline'))[0]['pdi_mean'],2)
        for k,v in [('coverage',0),('n_assets',2),('dfr',1)]:
            bad=dict(self.good,fleet_seed=1);bad[k]=v
            if k=='n_assets':bad['coverage']=.5
            with self.subTest(k=k),self.assertRaises(ContractError):aggregate([bad],('bias','pipeline'))

    def test_prepared_snapshot_does_not_reuse_mutable_identity(self):
        prepared=prepare_scoring(self.rows,self.f);original=prepared.score()
        self.assertEqual(original,score_run(self.rows,self.f,'P5'))
        with self.assertRaises(FrozenInstanceError):prepared._payload='{}'
        with self.assertRaises(TypeError):PreparedEvaluation('{}')
        self.rows[0]['priority']+=1
        self.assertEqual(prepared.score(),original)
        with self.assertRaises(ContractError):prepare_scoring(self.rows,self.f)

    def test_prepared_evaluation_grid_matches_full_validation(self):
        f=generate_fleet(n_assets=4);rows=run_pipeline(f,'P4V2');prepared=prepare_scoring(rows,f)
        for r in (2.,10.,1e100):
            kw=dict(evaluation_cost_ratio=r,human_false_negative_rate=.1,human_capacity=1,queue_delay_cost=.5)
            self.assertEqual(prepared.score(**kw),score_run(rows,f,'P4V2',**kw))


class AdapterAndPublicationTests(unittest.TestCase):
    def payload(self,evidence):
        return dict(asset_id=evidence['asset_id'],evidence_id=evidence['evidence_id'],hypothesis='',claims=[],recommendation='defer',stated_confidence=0.)

    def test_metadata_roundtrip_and_no_provider_on_verification(self):
        f=simple_fleet();session=AdapterSession(lambda e,c:AdapterResult(self.payload(e),'req-1','mock-v1',.1),prompt_version='fixture-v1',max_calls=3,max_cost=.3,cost_bound_per_call=.1)
        # Use exactly representable budget here; .1+.1+.1 conservatively exceeds .3.
        session.max_cost=.31
        rows=run_pipeline(f,adapter='live',live_fn=session)
        md=rows[0]['trace']['narratives'][0]['adapter_metadata'];self.assertEqual(md['responded_model_id'],'mock-v1')
        with tempfile.TemporaryDirectory() as t:
            save_run(f,rows,t,{},score=score_run(rows,f,'P4V2'))
            with patch.object(session,'provider',side_effect=AssertionError('provider called')):
                self.assertTrue(verify_run(t)['valid'])
        self.assertEqual(session.calls,3)

    def test_calls_cost_cancel_timeout_and_retry_fail_closed(self):
        f=simple_fleet();pack=build_evidence(f.assets[0],decision_cycle=5).as_dict()
        for options,pattern in [({'max_calls':1},'call_budget'),({'max_cost':.15,'cost_bound_per_call':.1},'cost_budget')]:
            session=AdapterSession(lambda e,c:AdapterResult(self.payload(e)),**options);session(pack,{})
            with self.assertRaisesRegex(ContractError,pattern):session(pack,{})
        session=AdapterSession(lambda e,c:None,cancelled=lambda:True)
        with self.assertRaisesRegex(ContractError,'cancelled'):session(pack,{})
        self.assertEqual(session.calls,0)
        provider=unittest.mock.Mock(side_effect=TimeoutError());session=AdapterSession(provider,max_retries=1)
        with self.assertRaisesRegex(ContractError,'transport'):session(pack,{})
        self.assertEqual(provider.call_count,2)

    def test_late_success_is_rejected_and_malformed_response_not_retried(self):
        times=iter([0.,0.,2.]);session=AdapterSession(lambda e,c:AdapterResult({}),timeout_seconds=1.,clock=lambda:next(times))
        with self.assertRaisesRegex(ContractError,'transport'):session({}, {})
        provider=unittest.mock.Mock(return_value={});session=AdapterSession(provider,max_retries=3)
        with self.assertRaisesRegex(ContractError,'format'):session({}, {})
        self.assertEqual(provider.call_count,1)

    def test_generate_and_examples_require_explicit_overwrite(self):
        with tempfile.TemporaryDirectory() as t,redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            out=str(Path(t)/'fleet.json');args=['generate','--assets','1','-o',out]
            self.assertEqual(main(args),0);before=Path(out).read_bytes()
            self.assertEqual(main(args),2);self.assertEqual(Path(out).read_bytes(),before)
            self.assertEqual(main(args+['--overwrite']),0)
            args=['examples','--extract',t];self.assertEqual(main(args),0);self.assertEqual(main(args),2);self.assertEqual(main(args+['--overwrite']),0)

    def test_nonempty_run_destination_rejected_before_inference(self):
        with tempfile.TemporaryDirectory() as t,patch('pdmguard.cli.run_pipeline',side_effect=AssertionError('inference started')),redirect_stderr(io.StringIO()):
            Path(t,'marker').write_text('preserve')
            self.assertEqual(main(['run','missing.json','-o',t]),2)

    def test_benchmark_semantic_verifier_rejects_rehashed_summary(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/'bench';run_benchmark(root,seeds=[2001],n_assets=1)
            self.assertTrue(verify_artifact(root,'benchmark')['valid'])
            rows=json.loads((root/'summary.json').read_text());rows[0]['cost_mean']+=1
            (root/'summary.json').write_text(json.dumps(rows));m=json.loads((root/'benchmark_manifest.json').read_text())
            m['files']['summary.json']=file_hash(root/'summary.json');m['manifest_sha256']=digest({k:v for k,v in m.items() if k!='manifest_sha256'})
            (root/'benchmark_manifest.json').write_text(json.dumps(m))
            with self.assertRaisesRegex(ContractError,'semantic'):verify_artifact(root,'benchmark')

    def test_sweep_reexecution_and_cancel_cleanup(self):
        with tempfile.TemporaryDirectory() as t,redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            root=Path(t);_write_fleet(simple_fleet(),root/'fleet.json')
            self.assertEqual(main(['sweep',str(root/'fleet.json'),'-o',str(root/'sweep')]),0)
            self.assertTrue(verify_artifact(root/'sweep','sweep')['valid'])
            with patch('pdmguard.cli.run_pipeline',side_effect=KeyboardInterrupt()):
                self.assertEqual(main(['sweep',str(root/'fleet.json'),'-o',str(root/'cancelled')]),130)
            self.assertFalse((root/'cancelled').exists());self.assertFalse(list(root.glob('.cancelled-*')))
