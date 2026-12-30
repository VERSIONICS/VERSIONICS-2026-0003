"""Regression and metamorphic tests for the four independently audited defects."""
import copy
import csv
import hashlib
import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from pdmguard import (generate_fleet, run_pipeline, score_run, fixed_threshold_variant,
                      budget_baseline, PipelineConfig, ContractError)
from pdmguard.cli import save_run, verify_run
from pdmguard.evidence import _slope, build_evidence, severity_from_facts
from pdmguard.validation import digest, canonical_json, validate_fleet
from pdmguard.benchmark import run_benchmark
from pdmguard.outputs import atomic_directory


def full_narrative(pack, context):
    return {'asset_id': pack['asset_id'], 'hypothesis': 'local regression fixture',
            'claims': [{'text': f['text'], 'channel': f['channel'], 'kind': f['kind'],
                        'value': f['value'], 'unit': f['unit'], 'cites': f['fid']}
                       for f in pack['facts']],
            'recommendation': 'defer', 'stated_confidence': 1., 'evidence_id': pack['evidence_id']}


def resign(root, records=None):
    """Maintain digests deliberately, so tests isolate semantics from byte hashes."""
    manifest = json.loads((root / 'run_manifest.json').read_text())
    if records is not None:
        manifest['records_sha256'] = digest(records)
        manifest['run_id'] = digest({k: v for k, v in manifest.items()
                                     if k not in ('manifest_sha256', 'files', 'run_id')})
        (root / 'audit.jsonl').write_text(''.join(canonical_json(dict(r, run_id=manifest['run_id'])) + '\n'
                                                 for r in records))
    manifest['files'] = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                         for name in manifest['files']}
    manifest['manifest_sha256'] = digest({k: v for k, v in manifest.items() if k != 'manifest_sha256'})
    (root / 'run_manifest.json').write_text(json.dumps(manifest))


class SemanticRecordTests(unittest.TestCase):
    def setUp(self):
        self.fleet = generate_fleet(n_assets=4)
        self.calls = 0
        def callback(pack, context):
            self.calls += 1
            return full_narrative(pack, context)
        self.rows = run_pipeline(self.fleet, pipeline='P4', adapter='live', live_fn=callback)

    def test_live_roundtrip_never_reinvokes_callback(self):
        before = self.calls
        score = score_run(self.rows, self.fleet, 'P4')
        with tempfile.TemporaryDirectory() as t:
            save_run(self.fleet, self.rows, t, {}, score=score)
            result = verify_run(t)
            self.assertTrue(result['valid'])
            self.assertEqual(result['reconstruction'], 'saved_narratives_exact')
            self.assertEqual(result['checks']['generation_reconstruction'], 'not_reexecuted')
            self.assertEqual(result['checks']['score_consistency'], 'passed')
        self.assertEqual(self.calls, before)

    def test_live_decision_and_gate_disagreement_rejected_by_score_and_save(self):
        self.rows[0]['decision'] = 'defer' if self.rows[0]['decision'] == 'act' else 'act'
        self.rows[0]['escalated'] = False
        with self.assertRaises(ContractError):
            score_run(self.rows, self.fleet, 'P4')
        with tempfile.TemporaryDirectory() as t, self.assertRaises(ContractError):
            save_run(self.fleet, self.rows, t, {})

    def test_live_critical_flag_mutation_rejected(self):
        self.rows[0]['missing_critical'] = True
        with self.assertRaises(ContractError):
            score_run(self.rows, self.fleet, 'P4')

    def test_live_finite_priority_mutation_rejected(self):
        self.rows[0]['priority'] += .1
        with self.assertRaises(ContractError):
            score_run(self.rows, self.fleet, 'P4')

    def test_live_accepted_facts_mutation_rejected(self):
        self.rows[0]['trace']['accepted_facts'][0]['value'] += .1
        with self.assertRaises(ContractError):
            score_run(self.rows, self.fleet, 'P4')

    def test_live_gate_mutation_rejected_even_if_record_matches(self):
        r = self.rows[0]
        decision = 'defer' if r['decision'] == 'act' else 'act'
        r.update(decision=decision, escalated=False)
        r['trace']['gate'].update(decision=decision, escalated=False)
        with self.assertRaises(ContractError):
            score_run(self.rows, self.fleet, 'P4')

    def test_saved_verification_fields_recomputed(self):
        for field, value in [('complete', False), ('decision_severity', 123.),
                             ('supported_fraction', .4), ('narrative_id', 'invented')]:
            rows = copy.deepcopy(self.rows)
            rows[0]['trace']['verifications'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ContractError):
                score_run(rows, self.fleet, 'P4')

    def test_updated_audit_digests_do_not_hide_live_mutation(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            save_run(self.fleet, self.rows, root, {})
            self.rows[0]['priority'] += .1
            resign(root, self.rows)
            with self.assertRaises(ContractError):
                verify_run(root)

    def test_no_reexecution_option_still_checks_local_semantics(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            save_run(self.fleet, self.rows, root, {})
            self.assertEqual(verify_run(root, reexecute=False)['checks']['record_semantics'],
                             'exact_from_saved_narratives')
            self.rows[0]['missing_critical'] = True
            resign(root, self.rows)
            with self.assertRaises(ContractError):
                verify_run(root, reexecute=False)

    def test_live_relabeling_and_repricing_remain_supported(self):
        for a in self.fleet.assets:
            a.needs_maintenance = not a.needs_maintenance
        self.fleet.policy_cost_ratio = None
        self.assertEqual(score_run(self.rows, self.fleet, 'P4', evaluation_cost_ratio=2.).evaluation_cost_ratio, 2.)

    def test_custom_configuration_has_same_offline_contract(self):
        rows = run_pipeline(self.fleet, adapter='live', live_fn=full_narrative,
                            config=PipelineConfig(False, True, False, False))
        self.assertEqual(rows[0]['trace']['execution']['pipeline'], 'CUSTOM')
        score_run(rows, self.fleet, 'CUSTOM')
        rows[0]['trace']['config']['escalation'] = True
        with self.assertRaises(ContractError):
            score_run(rows, self.fleet, 'CUSTOM')

    def test_fixed_threshold_variant_has_reconstructable_parent(self):
        original = run_pipeline(self.fleet, 'P5')
        frozen = copy.deepcopy(original)
        rows = fixed_threshold_variant(original, 20.)
        self.assertEqual(original, frozen)
        for parent, row in zip(original, rows):
            self.assertEqual(row['trace']['transform']['parent_record_sha256'], digest(parent))
            self.assertEqual(row['decision'], 'act' if parent['priority'] > 20. else 'defer')
        score_run(rows, self.fleet, 'P5')
        with tempfile.TemporaryDirectory() as t:
            save_run(self.fleet, rows, t, {}, score=score_run(rows, self.fleet, 'P5'))
            self.assertEqual(verify_run(t)['reconstruction'], 'exact')

    def test_undeclared_threshold_edit_is_rejected(self):
        rows = run_pipeline(self.fleet, 'P5')
        rows[0].update(threshold=20., reason='offline fixed-threshold sensitivity')
        with self.assertRaises(ContractError):
            score_run(rows, self.fleet, 'P5')

    def test_threshold_parent_or_settings_forgery_is_rejected(self):
        original = run_pipeline(self.fleet, 'P5')
        for key, value in [('parent_record_sha256', 'false'), ('threshold', 21.), ('kind', 'unlisted')]:
            rows = fixed_threshold_variant(original, 20.)
            rows[-1]['trace']['transform'][key] = value
            with self.subTest(key=key), self.assertRaises(ContractError):
                score_run(rows, self.fleet, 'P5')

    def test_threshold_variant_preserves_mandatory_abstention(self):
        self.fleet.assets[0].readings = [r for r in self.fleet.assets[0].readings if r.channel == 'oil_pressure']
        rows = fixed_threshold_variant(run_pipeline(self.fleet, 'P5'), 20.)
        self.assertEqual(rows[0]['decision'], 'abstain')
        self.assertTrue(rows[0]['missing_critical'])
        score_run(rows, self.fleet, 'P5')

    def test_budget_selection_is_recomputed_for_scoring(self):
        rows = budget_baseline(run_pipeline(self.fleet, 'P6'), 2)
        rows[0]['trace']['budget']['selected'] = not rows[0]['trace']['budget']['selected']
        with self.assertRaises(ContractError):
            score_run(rows, self.fleet, 'RISK')


class CsvConsistencyTests(unittest.TestCase):
    def mutate(self, edit, expect_valid=False, reexecute=True):
        fleet = generate_fleet(n_assets=3)
        records = run_pipeline(fleet, 'P5')
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            save_run(fleet, records, root, {})
            path = root / 'decisions.csv'
            with path.open(newline='') as fh:
                rows = list(csv.reader(fh))
            edit(rows)
            with path.open('w', newline='') as fh:
                csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator='\n').writerows(rows)
            resign(root)
            if expect_valid:
                self.assertEqual(verify_run(root, reexecute)['checks']['csv_consistency'], 'passed')
            else:
                with self.assertRaises(ContractError):
                    verify_run(root, reexecute)

    def test_csv_decision_disagreement_after_rehash_rejected(self):
        self.mutate(lambda rows: rows[1].__setitem__(rows[0].index('decision'), 'act' if rows[1][3] == 'defer' else 'defer'))

    def test_csv_priority_disagreement_after_rehash_rejected(self):
        self.mutate(lambda rows: rows[1].__setitem__(rows[0].index('priority'), '999'))

    def test_csv_escalated_disagreement_after_rehash_rejected(self):
        self.mutate(lambda rows: rows[1].__setitem__(rows[0].index('escalated'), 'True'))

    def test_csv_asset_disagreement_after_rehash_rejected(self):
        self.mutate(lambda rows: rows[1].__setitem__(0, 'other-asset'))

    def test_csv_missing_row_rejected(self):
        self.mutate(lambda rows: rows.pop())

    def test_csv_row_order_rejected(self):
        self.mutate(lambda rows: rows.__setitem__(slice(1, None), rows[:0:-1]))

    def test_csv_missing_or_duplicate_or_extra_columns_rejected(self):
        for mode in ('missing', 'duplicate', 'extra'):
            def edit(rows):
                if mode == 'missing':
                    for row in rows: row.pop()
                elif mode == 'duplicate': rows[0][-1] = rows[0][0]
                else:
                    for row in rows: row.append('extra')
            with self.subTest(mode=mode): self.mutate(edit)

    def test_csv_null_encoding_is_explicit(self):
        self.mutate(lambda rows: rows[1].__setitem__(rows[0].index('confidence'), 'None'))

    def test_csv_standard_quoting_and_newlines_accepted(self):
        self.mutate(lambda rows: None, expect_valid=True)

    def test_csv_checked_without_generation_reexecution(self):
        self.mutate(lambda rows: rows.pop(), reexecute=False)


class RelativeCycleTests(unittest.TestCase):
    def test_large_translations_match_fraction_reference(self):
        for xs in ([0, 1, 2], [0, 2, 3, 7, 8, 11], list(range(12))):
            ys = [80. + .267 * x + (i % 3) * .07 for i, x in enumerate(xs)]
            fx = list(map(Fraction, xs)); fy = list(map(Fraction, ys))
            mx = sum(fx) / len(fx); my = sum(fy) / len(fy)
            reference = float(sum((x-mx)*(y-my) for x, y in zip(fx, fy)) / sum((x-mx)**2 for x in fx))
            for shift in (0, 10**12, 2**52, 2**53-1-max(xs)):
                with self.subTest(xs=xs, shift=shift):
                    self.assertAlmostEqual(_slope([x+shift for x in xs], ys), reference, places=14)
                    self.assertEqual(_slope([x+shift for x in xs], ys), _slope(xs, ys))

    def test_original_audit_counterexample_and_threshold_neighbors(self):
        for slope, expected in ((.267, 'act'), (.2649, 'defer'), (.2651, 'act')):
            fleet = generate_fleet(n_assets=1, cycles=12)
            for r in fleet.assets[0].readings:
                r.value = {'vibration_rms': 6., 'bearing_temp': 80. + slope*r.cycle, 'oil_pressure': 2.5}[r.channel]
            fleet.assets[0].log = []
            shifted = copy.deepcopy(fleet)
            shift = 2**53-1-fleet.decision_cycle
            shifted.decision_cycle += shift
            for r in shifted.assets[0].readings: r.cycle += shift
            validate_fleet(fleet); validate_fleet(shifted)
            a = build_evidence(fleet.assets[0], decision_cycle=fleet.decision_cycle)
            b = build_evidence(shifted.assets[0], decision_cycle=shifted.decision_cycle)
            self.assertEqual(a.numeric('trend', 'bearing_temp').value, b.numeric('trend', 'bearing_temp').value)
            self.assertEqual(severity_from_facts(a), severity_from_facts(b))
            self.assertEqual(run_pipeline(fleet, 'P5')[0]['decision'], expected)
            self.assertEqual(run_pipeline(shifted, 'P5')[0]['decision'], expected)

    def test_irregular_cycle_evidence_translation(self):
        fleet = generate_fleet(n_assets=1, cycles=12)
        fleet.assets[0].readings = [r for r in fleet.assets[0].readings if r.cycle in (0, 2, 3, 7, 8, 11)]
        fleet.assets[0].log = []
        shifted = copy.deepcopy(fleet); offset = 2**53-12
        shifted.decision_cycle += offset
        for r in shifted.assets[0].readings: r.cycle += offset
        for pipeline in ('P5', 'P6'):
            a, b = run_pipeline(fleet, pipeline)[0], run_pipeline(shifted, pipeline)[0]
            for field in ('priority', 'decision', 'threshold', 'missing_critical'):
                self.assertEqual(a[field], b[field])


class BenchmarkTransactionTests(unittest.TestCase):
    def test_nonempty_destination_refused_before_simulation(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t); old = root/'old_plot.svg'; old.write_text('old')
            with patch('pdmguard.benchmark.generate_fleet') as generate:
                with self.assertRaises(ContractError): run_benchmark(root, seeds=[2001], n_assets=2)
                generate.assert_not_called()
            self.assertEqual(old.read_text(), 'old'); self.assertEqual(list(root.iterdir()), [old])

    def test_failure_after_worked_run_allows_clean_retry(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)/'results'
            def interrupt(fleet, *a, **kw):
                if fleet.bias == 'B1': raise ContractError('controlled failure after reference')
                return run_pipeline(fleet, *a, **kw)
            with patch('pdmguard.benchmark.run_pipeline', side_effect=interrupt):
                with self.assertRaises(ContractError): run_benchmark(root, seeds=[2001], n_assets=2)
            self.assertFalse(root.exists()); self.assertEqual(list(Path(t).iterdir()), [])
            self.assertEqual(len(run_benchmark(root, seeds=[2001], n_assets=2)), 84)
            self.assertEqual(json.loads((root/'benchmark_manifest.json').read_text())['status'], 'complete')

    def test_main_table_write_failure_does_not_publish(self):
        from pdmguard.cli import _rows_to_csv
        def interrupt(rows, path, *a, **kw):
            if Path(path).name == 'benchmark.csv': raise OSError('controlled table write failure')
            return _rows_to_csv(rows, path, *a, **kw)
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)/'results'; root.mkdir()
            with patch('pdmguard.cli._rows_to_csv', side_effect=interrupt):
                with self.assertRaises(OSError): run_benchmark(root, seeds=[2001], n_assets=2)
            self.assertTrue(root.is_dir()); self.assertEqual(list(root.iterdir()), [])
            self.assertEqual(list(Path(t).iterdir()), [root])

    def test_completion_manifest_failure_does_not_publish(self):
        from pdmguard.cli import write_json
        def interrupt(path, value):
            if Path(path).name == 'benchmark_manifest.json': raise OSError('controlled manifest write failure')
            return write_json(path, value)
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)/'results'
            with patch('pdmguard.cli.write_json', side_effect=interrupt):
                with self.assertRaises(OSError): run_benchmark(root, seeds=[2001], n_assets=2)
            self.assertFalse(root.exists()); self.assertEqual(list(Path(t).iterdir()), [])

    def test_success_manifest_covers_all_core_files(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)/'results'; run_benchmark(root, seeds=[2001], n_assets=2)
            manifest = json.loads((root/'benchmark_manifest.json').read_text())
            self.assertEqual(manifest['manifest_sha256'], digest({k: v for k, v in manifest.items() if k != 'manifest_sha256'}))
            files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in root.rglob('*') if p.is_file() and p.name != 'benchmark_manifest.json'}
            self.assertEqual(manifest['files'], files)
            self.assertTrue(verify_run(root/'worked_run')['valid'])

    def test_destination_change_during_work_preserves_external_file(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)/'results'
            with self.assertRaises(ContractError):
                with atomic_directory(root) as staging:
                    (staging/'new').write_text('new')
                    root.mkdir(); (root/'external').write_text('retain')
            self.assertEqual((root/'external').read_text(), 'retain')
            self.assertEqual(list(Path(t).iterdir()), [root])


if __name__ == '__main__': unittest.main()
