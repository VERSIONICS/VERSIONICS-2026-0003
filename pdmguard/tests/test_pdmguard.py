"""Tests for pdmguard.

The tests are written against the properties the pipeline claims, not against
its current numbers: a guardrail that stops working should fail a test here
rather than quietly change a figure in the documentation.
"""
from __future__ import annotations

import io
import json
import math
import os
import tempfile
import unittest
import contextlib

from pdmguard import (generate_fleet, build_evidence as _build_evidence, narrate, verify_narrative,
                      gate, act_threshold, run_pipeline, score_run, kendall_tau,
                      BIAS_CONDITIONS, PIPELINES, __version__)
from pdmguard.evidence import Claim, severity_from_facts, severity_from_claims, ACT_SEVERITY
from pdmguard.cli import main as cli_main


def build_evidence(asset, **kw):
    kw.setdefault("decision_cycle", 39)
    return _build_evidence(asset, **kw)


def fleet(**kw):
    kw.setdefault("n_assets", 40)
    kw.setdefault("seed", 7)
    return generate_fleet(**kw)


class TestFleet(unittest.TestCase):
    def test_the_same_seed_gives_the_same_fleet(self):
        a, b = fleet(), fleet()
        self.assertEqual([x.asset_id for x in a.assets], [x.asset_id for x in b.assets])
        self.assertEqual([x.needs_maintenance for x in a.assets],
                         [x.needs_maintenance for x in b.assets])
        self.assertEqual([r.value for r in a.assets[0].readings],
                         [r.value for r in b.assets[0].readings])

    def test_every_bias_condition_generates(self):
        for bias in BIAS_CONDITIONS:
            f = fleet(bias=bias)
            self.assertEqual(len(f.assets), 40, bias)

    def test_class_imbalance_actually_imbalances(self):
        base = sum(1 for a in fleet(n_assets=200).assets if a.needs_maintenance)
        rare = sum(1 for a in fleet(n_assets=200, bias="B1").assets if a.needs_maintenance)
        self.assertLess(rare, base / 2)

    def test_reporting_bias_removes_log_entries(self):
        base = sum(len(a.log) for a in fleet(n_assets=200).assets)
        thin = sum(len(a.log) for a in fleet(n_assets=200, bias="B2").assets)
        self.assertLess(thin, base)

    def test_an_unknown_bias_is_refused_by_name(self):
        with self.assertRaises(ValueError) as caught:
            generate_fleet(bias="B9")
        self.assertIn("B9", str(caught.exception))

    def test_an_unstated_cost_ratio_is_not_silently_one(self):
        f = fleet(bias="B4")
        self.assertIsNone(f.policy_cost_ratio)
        self.assertEqual(f.cost_ratio, 10.0)


class TestEvidence(unittest.TestCase):
    def test_every_fact_carries_a_value_a_unit_and_a_source(self):
        pack = build_evidence(fleet().assets[0])
        self.assertGreater(len(pack.facts), 5)
        for f in pack.facts:
            self.assertTrue(f.unit, f.fid)
            self.assertTrue(f.source, f.fid)
            self.assertIsInstance(f.value, float)

    def test_severity_separates_the_two_classes(self):
        f = fleet(n_assets=200)
        need = [severity_from_facts(build_evidence(a)) for a in f.assets if a.needs_maintenance]
        ok = [severity_from_facts(build_evidence(a)) for a in f.assets if not a.needs_maintenance]
        self.assertGreater(min(need), max(ok),
                           "the action threshold is only meaningful if the "
                           "evidence separates the classes")


class TestFaithfulness(unittest.TestCase):
    """G2 must catch each of the four ways a claim can be wrong."""

    def setUp(self):
        self.f = fleet()
        self.asset = self.f.assets[0]
        self.pack = build_evidence(self.asset)
        self.narr = narrate(self.pack, self.asset, self.f, seed=0)[0]

    def test_a_claim_citing_a_fact_that_does_not_exist_is_ungrounded(self):
        n = self.narr
        n.claims = [Claim("a harmonic indicates wear", "vibration_rms", "trend",
                          0.4, "mm/s/cycle", "vibration_rms.harmonic")]
        r = verify_narrative(n, self.pack)
        self.assertEqual(r.n_unsupported, 1)
        self.assertEqual(r.verdicts[0].reason, "ungrounded")

    def test_a_plausible_but_wrong_number_is_caught(self):
        f = self.pack.numeric("level", "vibration_rms")
        n = self.narr
        n.claims = [Claim("x", f.channel, f.kind, f.value * 1.6, f.unit, f.fid)]
        r = verify_narrative(n, self.pack)
        self.assertEqual(r.verdicts[0].reason, "numeric")

    def test_a_claim_in_the_opposite_direction_is_caught(self):
        """The fourth failure: the fact exists, the sign is reversed."""
        f = self.pack.numeric("trend", "bearing_temp")
        self.assertNotEqual(f.value, 0.0, "the fixture trend must be non-zero")
        n = self.narr
        n.claims = [Claim("x", f.channel, f.kind, -f.value, f.unit, f.fid)]
        r = verify_narrative(n, self.pack)
        self.assertEqual(r.verdicts[0].reason, "directional")
        self.assertEqual(r.n_unsupported, 1)

    def test_targeted_regeneration_is_used_and_bounded(self):
        """`regenerate` replaces the narrative and stops at max_rounds."""
        f = self.pack.numeric("level", "vibration_rms")
        n = self.narr
        n.claims = [Claim("x", f.channel, f.kind, f.value * 1.6, f.unit, f.fid)]
        calls = []

        def regen(current, bad, round_no):
            calls.append(round_no)
            fixed = Claim("x", f.channel, f.kind, f.value, f.unit, f.fid)
            current.claims = [fixed] if round_no >= 1 else [current.claims[0]]
            return current

        r = verify_narrative(n, self.pack, regenerate=regen, max_rounds=2)
        self.assertEqual(calls, [0, 1])
        self.assertEqual(r.regenerated, 2)
        self.assertEqual(r.n_unsupported, 0)
        r2 = verify_narrative(narrate(self.pack, self.asset, self.f, seed=0)[0],
                              self.pack, regenerate=regen, max_rounds=0)
        self.assertEqual(r2.regenerated, 0)

    def test_a_claim_in_the_wrong_unit_is_caught(self):
        f = self.pack.numeric("level", "vibration_rms")
        n = self.narr
        n.claims = [Claim("x", f.channel, f.kind, f.value, "furlongs", f.fid)]
        r = verify_narrative(n, self.pack)
        self.assertEqual(r.verdicts[0].reason, "unit")

    def test_a_correct_claim_survives(self):
        f = self.pack.numeric("level", "vibration_rms")
        n = self.narr
        n.claims = [Claim("x", f.channel, f.kind, f.value, f.unit, f.fid)]
        r = verify_narrative(n, self.pack)
        self.assertEqual(r.n_unsupported, 0)
        self.assertEqual(len(r.kept), 1)

    def test_an_unsupported_claim_never_reaches_the_work_order(self):
        """The property the whole stage exists for."""
        n = self.narr
        bad = Claim("invented", "bearing_temp", "trend", 9.9, "degC/cycle",
                    "bearing_temp.harmonic")
        n.claims = list(n.claims) + [bad]
        r = verify_narrative(n, self.pack)
        self.assertNotIn(bad, r.kept)
        self.assertLess(severity_from_claims(r.kept),
                        severity_from_claims(n.claims))


class TestGate(unittest.TestCase):
    def test_the_threshold_follows_the_cost_ratio(self):
        self.assertAlmostEqual(act_threshold(1.0), 0.5)
        self.assertAlmostEqual(act_threshold(10.0), 1 / 11)
        self.assertLess(act_threshold(50.0), act_threshold(10.0))

    def test_an_unstated_ratio_falls_back_to_symmetry_rather_than_guessing(self):
        with self.assertRaises(ValueError):
            act_threshold(float("nan"))
        self.assertAlmostEqual(act_threshold(None), 0.5)

    def test_a_negative_ratio_is_refused(self):
        with self.assertRaises(ValueError):
            act_threshold(-3.0)

    def test_too_little_evidence_escalates_rather_than_deciding(self):
        f = fleet()
        asset = f.assets[0]
        pack = build_evidence(asset, window=2)
        narrs = narrate(pack, asset, f, seed=0, samples=3)
        results = [verify_narrative(n, pack) for n in narrs]
        g = gate(narrs, results, pack, 10.0, severity=1.0,
                 act_severity=ACT_SEVERITY, min_readings=99)
        self.assertEqual(g.decision, "abstain")
        self.assertTrue(g.escalated)
        self.assertIn("insufficient evidence", g.reason)

    def test_disagreement_between_samples_lowers_confidence(self):
        import copy
        from pdmguard import Narrative
        f = fleet(); asset = f.assets[0]; pack = build_evidence(asset)
        claims = [Claim(x.text,x.channel,x.kind,x.value,x.unit,x.fid) for x in pack.facts]
        n = Narrative(asset.asset_id,"test",claims,"defer",1.,"replay",pack.evidence_id)
        narrs = [copy.deepcopy(n) for _ in range(3)]
        results = [verify_narrative(x,pack) for x in narrs]
        agree = gate(narrs,results,pack,10.)
        narrs[2].claims = []
        results = [verify_narrative(x,pack) for x in narrs]
        split = gate(narrs,results,pack,10.)
        self.assertLess(split.confidence,agree.confidence)


class TestPipeline(unittest.TestCase):
    def test_every_pipeline_runs_on_every_bias_condition(self):
        for bias in BIAS_CONDITIONS:
            f = fleet(bias=bias)
            for p in PIPELINES:
                recs = run_pipeline(f, pipeline=p, samples=2)
                self.assertEqual(len(recs), len(f.assets), f"{p}/{bias}")

    def test_grounding_reduces_the_hallucination_rate(self):
        """G1 is the difference between P1 and P2 and should show as CHR."""
        f = fleet(n_assets=80)
        p1 = score_run(run_pipeline(f, pipeline="P1"), f, "P1")
        p2 = score_run(run_pipeline(f, pipeline="P2"), f, "P2")
        self.assertGreater(p1.chr, p2.chr * 3)

    def test_verification_lowers_the_flip_rate(self):
        f = fleet(n_assets=120, bias="B1")
        p2 = score_run(run_pipeline(f, pipeline="P2"), f, "P2")
        p3 = score_run(run_pipeline(f, pipeline="P3"), f, "P3")
        self.assertLessEqual(p3.dfr, p2.dfr)

    def test_the_gate_escalates_some_and_not_all(self):
        f = fleet(n_assets=120)
        recs = run_pipeline(f, pipeline="P4", samples=3)
        esc = sum(1 for r in recs if r["escalated"])
        self.assertGreater(esc, 0)
        self.assertLess(esc, len(recs))

    def test_a_run_is_reproducible(self):
        f = fleet()
        a = run_pipeline(f, pipeline="P4", samples=3, seed=1)
        b = run_pipeline(f, pipeline="P4", samples=3, seed=1)
        self.assertEqual(a, b)

    def test_the_no_narrative_baseline_applies_the_fixed_threshold(self):
        """P5 must use the documented inherited threshold, which is not calibrated."""
        f = fleet(n_assets=60)
        recs = run_pipeline(f, pipeline="P5")
        for a, r in zip(f.assets, recs):
            sev = severity_from_facts(build_evidence(a))
            self.assertEqual(r["decision"], "act" if sev > ACT_SEVERITY else "defer")
        s = score_run(recs, f, "P5")
        self.assertEqual(s.dfr, 0.0, "on the reference condition the evidence "
                                     "threshold separates the classes")

    def test_an_unknown_pipeline_is_refused_by_name(self):
        with self.assertRaises(ValueError) as caught:
            run_pipeline(fleet(), pipeline="P9")
        self.assertIn("P9", str(caught.exception))

    def test_kendall_tau_endpoints(self):
        self.assertAlmostEqual(kendall_tau([1, 2, 3], [1, 2, 3]), 1.0)
        self.assertAlmostEqual(kendall_tau([1, 2, 3], [3, 2, 1]), -1.0)


class TestAdapters(unittest.TestCase):
    def test_the_live_adapter_is_off_by_default_and_says_why(self):
        f = fleet()
        pack = build_evidence(f.assets[0])
        with self.assertRaises(ValueError) as caught:
            narrate(pack, f.assets[0], f, adapter="live")
        msg = str(caught.exception)
        self.assertIn("optional", msg)
        self.assertIn("credential", msg)

    def test_the_live_adapter_works_when_a_callable_is_supplied(self):
        f = fleet()
        asset = f.assets[0]
        pack = build_evidence(asset)
        fact = pack.numeric("level", "vibration_rms")

        def fake_model(pack_dict, ctx):
            return {"asset_id": pack_dict["asset_id"], "evidence_id": pack_dict["evidence_id"], "hypothesis": "test",
                    "claims": [{"text": "t", "channel": fact.channel,
                                "kind": fact.kind, "value": fact.value,
                                "unit": fact.unit, "cites": fact.fid}],
                    "recommendation": "defer", "stated_confidence": 0.6}

        out = narrate(pack, asset, f, adapter="live", live_fn=fake_model)
        self.assertEqual(out[0].adapter, "live")
        self.assertEqual(verify_narrative(out[0], pack).n_unsupported, 0)

    def test_replay_round_trips_a_recorded_narrative(self):
        f = fleet()
        asset = f.assets[0]
        pack = build_evidence(asset)
        rec = narrate(pack, asset, f, seed=0)[0]
        fixtures = {pack.asset_id: [json.loads(json.dumps(rec.as_dict()))]}
        for r in fixtures[pack.asset_id]:
            r.pop("adapter", None)
        back = narrate(pack, asset, f, adapter="replay", fixtures=fixtures)[0]
        self.assertEqual(back.hypothesis, rec.hypothesis)
        self.assertEqual(len(back.claims), len(rec.claims))

    def test_replay_without_fixtures_is_refused(self):
        f = fleet()
        pack = build_evidence(f.assets[0])
        with self.assertRaises(ValueError):
            narrate(pack, f.assets[0], f, adapter="replay")


class TestCli(unittest.TestCase):
    def _run(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli_main(argv)
        return code, buf.getvalue()

    def test_generate_then_run_then_sweep(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "fleet.json")
            code, out = self._run(["generate", "--assets", "30", "-o", fp])
            self.assertEqual(code, 0)
            self.assertTrue(os.path.isfile(fp))

            outdir = os.path.join(tmp, "report")
            code, out = self._run(["run", fp, "--pipeline", "P4", "-o", outdir])
            self.assertEqual(code, 0)
            self.assertIn("CHR", out)
            self.assertTrue(os.path.isfile(os.path.join(outdir, "decisions.csv")))
            with open(os.path.join(outdir, "score.json"), encoding="utf-8") as fh:
                score = json.load(fh)
            self.assertEqual(score["n_assets"], 30)

            sweepdir = os.path.join(tmp, "sweep")
            code, out = self._run(["sweep", fp, "-o", sweepdir])
            self.assertEqual(code, 0)
            self.assertTrue(os.path.isfile(os.path.join(sweepdir, "coverage_risk.csv")))

    def test_a_bad_fleet_path_fails_as_an_error_not_a_traceback(self):
        code, _ = self._run(["run", "/nonexistent/fleet.json"])
        self.assertEqual(code, 2)

    def test_two_runs_into_different_directories_are_byte_identical(self):
        """The claim the article makes about determinism, checked on disk."""
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "fleet.json")
            self._run(["generate", "--assets", "30", "--bias", "B3", "-o", fp])
            d1, d2 = os.path.join(tmp, "one"), os.path.join(tmp, "two")
            self.assertEqual(self._run(["run", fp, "--pipeline", "P4", "-o", d1])[0], 0)
            self.assertEqual(self._run(["run", fp, "--pipeline", "P4", "-o", d2])[0], 0)
            for name in ("decisions.csv", "score.json"):
                with open(os.path.join(d1, name), "rb") as a, \
                     open(os.path.join(d2, name), "rb") as b:
                    self.assertEqual(a.read(), b.read(), name)

    def test_a_malformed_fleet_file_is_refused_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "bad.json")
            with open(fp, "w", encoding="utf-8") as fh:
                json.dump({"assets": []}, fh)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code, _ = self._run(["run", fp, "-o", os.path.join(tmp, "r")])
            self.assertEqual(code, 2)
            self.assertIn("not a fleet file", err.getvalue())

    def test_replay_is_reachable_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "fleet.json")
            self._run(["generate", "--assets", "12", "-o", fp])
            f = fleet(n_assets=12)
            fixtures = {}
            for a in f.assets:
                pack = build_evidence(a)
                rec = narrate(pack, a, f, seed=0)[0].as_dict()
                rec.pop("adapter", None)
                fixtures[a.asset_id] = [rec]
            fx = os.path.join(tmp, "narratives.json")
            with open(fx, "w", encoding="utf-8") as fh:
                json.dump(fixtures, fh)
            out = os.path.join(tmp, "r")
            code, text = self._run(["run", fp, "--pipeline", "P3",
                                    "--adapter", "replay", "--samples", "1", "--fixtures", fx, "-o", out])
            self.assertEqual(code, 0)
            self.assertIn("replay", text)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code, _ = self._run(["run", fp, "--adapter", "replay", "-o", out])
            self.assertEqual(code, 2)
            self.assertIn("--fixtures", err.getvalue())




class TestExamplesExtraction(unittest.TestCase):
    def test_the_copies_of_the_reproduction_script_are_identical(self):
        """One copy ships in the wheel for `pdmguard examples`, one sits at the
        repository root for source checkouts, and `examples --extract` writes a
        third. None may drift. The extracted copy is checked always; the
        repository copy whenever the test runs from a source checkout, so the
        test passes rather than skips from an installed wheel."""
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        inside = os.path.join(here, "examples", "reproduce_paper.py")
        with open(inside, encoding="utf-8") as fh:
            shipped = fh.read()
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cli_main(["examples", "--extract", tmp])
            with open(os.path.join(tmp, "examples", "reproduce_paper.py"), encoding="utf-8") as fh:
                self.assertEqual(fh.read(), shipped)
        root = os.path.join(os.path.dirname(here), "examples", "reproduce_paper.py")
        if os.path.isfile(root):
            with open(root, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), shipped)

    def test_extract_skips_caches_and_writes_the_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cli_main(["examples", "--extract", tmp])
            self.assertEqual(code, 0)
            files = os.listdir(os.path.join(tmp, "examples"))
            self.assertIn("reproduce_paper.py", files)
            self.assertFalse([f for f in files if f.startswith("__")])


class TestNumericValidation(unittest.TestCase):
    """Raised in artifact review: numeric arguments escaped the naming discipline.

    A malformed number used to produce a result-shaped answer — an empty fleet
    whose metrics are all zero, or a run in which every decision escalates —
    where a malformed category was refused by name.
    """

    def test_a_non_positive_asset_count_is_refused(self):
        for bad in (-5, 0, 3.5, "many"):
            with self.assertRaises(ValueError, msg=f"accepted {bad!r}") as caught:
                generate_fleet(n_assets=bad)
            self.assertIn("n_assets", str(caught.exception))

    def test_a_degenerate_cycle_count_is_refused(self):
        for bad in (1, 0, -3):
            with self.assertRaises(ValueError):
                generate_fleet(cycles=bad)

    def test_a_non_positive_cost_ratio_is_refused_and_points_at_b4(self):
        for bad in (0, -10.0, float("nan")):
            with self.assertRaises(ValueError) as caught:
                generate_fleet(cost_ratio=bad)
            self.assertIn("B4", str(caught.exception))
        # B4 remains the way to model an unstated ratio
        self.assertIsNone(generate_fleet(n_assets=5, bias="B4").policy_cost_ratio)

    def test_an_abstention_threshold_outside_the_unit_interval_is_refused(self):
        f = fleet(n_assets=10)
        for bad in (5.0, -1.0, 1.5):
            with self.assertRaises(ValueError) as caught:
                run_pipeline(f, pipeline="P4", abstain_below=bad)
            self.assertIn("[0, 1]", str(caught.exception))
        # the endpoints themselves remain legal
        for ok in (0.0, 1.0):
            self.assertEqual(len(run_pipeline(f, pipeline="P4", abstain_below=ok)), 10)

    def test_sample_and_window_counts_are_refused_when_degenerate(self):
        f = fleet(n_assets=10)
        with self.assertRaises(ValueError):
            run_pipeline(f, pipeline="P4", samples=0)
        with self.assertRaises(ValueError):
            run_pipeline(f, pipeline="P4", window=0)

    def test_a_boolean_is_not_a_count(self):
        """bool subclasses int, so True would otherwise pass as a fleet of one."""
        for kw in ({"n_assets": True}, {"cycles": True}, {"cost_ratio": True}):
            with self.assertRaises(ValueError, msg=f"accepted {kw!r}"):
                generate_fleet(**kw)
        f = fleet(n_assets=10)
        for kw in ({"samples": True}, {"window": True},
                   {"abstain_below": True}, {"abstain_below": False}):
            with self.assertRaises(ValueError, msg=f"accepted {kw!r}"):
                run_pipeline(f, pipeline="P4", **kw)
        # the numeric endpoints it could be confused with remain legal
        for ok in (0.0, 1.0, 0, 1):
            self.assertEqual(len(run_pipeline(f, pipeline="P4", abstain_below=ok)), 10)

    def test_an_infinite_cost_ratio_is_refused(self):
        """1.1 adopts strict finite JSON for all cost and confidence values."""
        with self.assertRaises(ValueError):
            generate_fleet(n_assets=10, seed=3, cost_ratio=float("inf"))
        with self.assertRaises(ValueError):
            act_threshold(float("inf"))


if __name__ == "__main__":
    unittest.main()
