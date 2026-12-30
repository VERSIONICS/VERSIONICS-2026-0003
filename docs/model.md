# Model and evaluation specification

For observations in [max(0, decision_cycle - window + 1), decision_cycle], level is the mean rounded to three decimal places, trend is an ordinary least-squares slope against actual cycles rounded to four decimal places, and exceedance counts strict threshold breaches. Duplicate channel/cycle observations are rejected; data before or after the window do not enter these facts. Major-event history includes only entries at or before the decision cycle. The built-in channel alarm limits remain 7.1 mm/s, 95 degC and 1.8 bar. These are simulation settings, not validated plant-specific safety limits.

The severity S is vibration exceedance count + 40 × temperature trend + 0.4 × vibration level. Required channels are vibration_rms and bearing_temp, each with at least six observations in the window and a latest observation no more than two cycles old. Oil pressure is retained as contextual evidence but is not in this severity function. A missing required fact produces unknown severity, never a zero severity. A request for fewer than six cycles can legitimately return insufficient evidence.

The fixed action rule is S > 13. The threshold, coefficients and logistic scale are design constants inherited from 1.0.1. They were not fitted on the 1.1.0 test fleets. A separate development check describes separation, not model training or proof of generalization.

A verified narrative must reference the current asset and evidence ID. Claim identity comprises cites, channel, kind and unit. The numeric tolerance is relative error <= 5%, with absolute tolerance 1e-9 at a zero-valued fact. Repeated identical claims are idempotent. A citation with conflicting structured values is rejected as a group. Decision values and accepted output text are reconstructed from canonical facts. Free text in raw narrative/hypothesis is retained as untrusted audit material, not certified as factual or causal.

Unique supported citations divided by unique cited IDs is primary support; empty narratives have support zero. The first sample is primary and must contain all required facts. P4V2 uses support-v2: complete samples supporting the primary candidate action / requested sample count. Candidate and sample actions use the same actual cost policy. Incomplete samples stay in the denominator. C = support × (0.55 + 0.45 A) × (0.85 + 0.15 stated_confidence). Critical missing facts force C=0; optional escalation is C<0.72. The trace keeps full precision and comparison_margin. Appending incomplete samples cannot increase authorization. Repeated complete samples are not independent evidence. P4 alone retains majority-v1 for comparison; other historical preset names retain their original gate variant. Custom policies use support-v2.

The mathematical cost rule is q = logistic((S-13)/4.55), act iff q > 1/(1+r). The implemented comparison is S−13+4.55 ln(r)>0, with stable summation and a 100-digit near-boundary fallback. Unknown ratio uses r=1; equality defers. Displayed endpoints of q/threshold do not control the action. This does not calibrate q or make C a failure probability. All standard policies retain the original severity definition and generator streams.

Input facts and derived severity are bounded by magnitude 1e100. An otherwise valid fleet can be outside the supported derived calculation domain; run_pipeline rejects that case during inference before invoking providers, rather than returning a record that cannot be validated. Costs have a separate finite nonnegative output domain. Counts are strict non-boolean integers. Raw proportions and PDI are checked against [0,1] and [0,2], with conditional null values and denominator consistency. Aggregate means of counts are real-valued outputs, not raw counts.

Repeated human-assumption analyses use prepare_scoring to validate once and retain immutable sufficient statistics bound to record, evaluation-fleet and core-source digests. The public score_run entry point still revalidates mutable inputs on every call. Changing outcome labels requires a new snapshot.

Input CHR is unsupported structured claims / all structured claims across the requested samples. Output CHR uses the primary emitted facts or, for unverified baselines, the primary unfiltered claims. Undefined CHR is null for evidence-only methods. The output of the unverified majority decision is documented separately from these primary-claim error counts.

DFR = (false alarms + autonomous misses)/all assets. Selective error uses autonomous decisions as its denominator. Coverage is autonomous decisions/all assets. Escalated failures and critical missing-fact rates are reported separately. PDI = 1 - Kendall tau-b over pairs with a defined priority and known evaluation urgency; priority coverage is always reported. Ties common to both rankings are excluded from single-sided tie terms. Undefined tau-b and conditional risks are null, not zero. Comparing PDI at different priority coverage requires caution.

Expected cost = false alarms + r_eval × misses + review_charge × escalations + r_eval × human_fn × escalated_failures + human_fp × escalated_healthy + delay_charge × queued_cases. Queued cases = max(0, escalations - capacity) when capacity is specified. This is a stylized per-case penalty, not a dynamic queue simulation. Default human_fn and human_fp are zero, charge is 0.25, and capacity is unlimited. Sensitivities vary these assumptions explicitly.

Test fleets use ten independent seeds and 120 assets each. The interval unit is a fleet, not each correlated asset across six conditions. Percentile intervals use 2000 bootstrap resamples of fleet-level values with fixed resampling seed 8011. Paired differences are formed within each fleet before resampling. These descriptive intervals summarize the specified generator; they do not cover industrial sites or untested language models.


## Numerical and record consistency in 1.3.0

Trends use relative integer cycle coordinates and stable sums; a common valid cycle translation does not change the fitted slope. Captured narratives are deterministically reverified before scoring, saving or run verification. Explicit fixed-threshold variants preserve a digest of the reconstructable P5 parent. These checks concern internal consistency, not sensor truth or provider authentication.

## Fourth-round boundary contracts (1.4.0)

The logistic score no longer clamps the normalized severity to [-30,30]. For a margin below -30 the equivalent form exp(m)/(1+exp(m)) avoids overflow; the ordinary range retains its prior arithmetic. Finite floating-point precision still permits zero/one endpoints. At severity -1000 and policy ratio 1e20, q is about 2.0409e-97 and the cost rule defers; the former clamp incorrectly made it act. This numerical repair does not calibrate q or establish optimal decisions.

Scoring names must match reconstructed execution or its budget transform. P5 threshold variants keep the P5 label; custom names denote the configuration stored in their trace, not a claim of equivalence to a built-in preset. JSONL lines use strict JSON parsing, including duplicate keys and nonfinite values. Standalone sweeps use atomic publication and record actual execution/evaluation settings. Plot coverage uses the full [0,1] domain. A present parent benchmark manifest is checked against the plot inputs; other benchmark files are outside that plotting check.

## Fifth audit contracts in 1.5.0

Canonical numeric rounding occurs before severity and gating. It is part of the implemented simulation rule, not only display formatting. P1's latest-reading control also excludes observations outside the declared inclusive window; absence of a channel yields no channel claim.

Local evidence validation recomputes telemetry facts and coverage from stored readings, validates register/history representations, and then checks the content ID. It does not recover raw register/log records or authenticate telemetry. Fleet-bound scoring separately checks source summaries. Aggregate input groups require unique fleet seeds; valid-seed counts exclude null metrics, with null interval bounds for a single valid fleet. This prevents duplicate rows from silently becoming additional independent units, without showing that the preceding default experiment had duplicates.

## Sixth audit condition and statistical contracts

`inference_context` records bias and context_note at decision generation. Validated collections are homogeneous in this context and the inference policy cost. Evaluation labels and costs are separate: score metadata uses the recorded condition even when the supplied evaluation fleet's descriptive metadata differs. Saving and verification require context equality with the saved input.

Finite JSON scalar group identities distinguish null, boolean, string and numeric representations. After group validation, fleets are ordered by seed before bootstrap sampling; paired contrasts follow the same order. This changes the former row-order sensitivity, not the statistical independence assumptions or interval interpretation.


## Seventh audit policy identity and cost arithmetic

Preset names are reserved for their documented switches or explicit baseline/transform paths. A configuration without a name is CUSTOM, while an ordinary no-configuration call was P4 in 1.7.0; the default since 1.8.0 is P4V2. Cost is computed with a stable sum of the six count-based terms in the equation above; reordering records cannot change the score through accumulation order. Multiplications and the final result still use finite-precision floating-point arithmetic.

Every run records the exact core-source fingerprint. Verification requires it and the software version to match the current installation, even without generation reexecution. Tests, examples, dependencies and platform binaries are outside that fingerprint. The check establishes compatibility with local code, not a signed or trusted release.

## Version 1.9 research and integrity boundaries

The probability-distance-v2 risk transform retains exact same-side monotonic ordering and high-precision cross-side probability distance. Integer event identities are exact. All deterministic evidence packs are preflighted before a provider call. Managed requests bind logical context and evidence separately from transport controls. The standard 21-point sweep, fixed main and supplemental experiment profiles, and fixed-inference sensitivity rows now have cross-file contracts. See adapters.md and migration.md.

The opt-in experimental module supplies a separate overlapping generator, telemetry arrival sidecars and a dynamic review queue. These do not change the default generator, default q/C, physical sensor assumptions or static human cost equation. The separate calibration experiment is frozen before held-out testing; it does not establish industrial calibration.
