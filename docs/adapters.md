# Narrative adapters

The template adapter is deterministic for a given observation identity, narrative seed and sample number. It injects omitted facts, distorted numbers and unsupported citations. Its error rates are simulation parameters. Its samples are independently seeded pseudo-random draws, not evidence of independent errors in real models.

Replay fixtures are JSON objects mapping asset IDs to lists of records. Every record must contain asset_id, evidence_id, hypothesis, claims, recommendation and stated_confidence. `adapter` may optionally be present and is replaced by replay. Each claim contains text, channel, kind, value, unit and cites. Use `narrate(...)[0].as_dict()` to create a correctly bound record, then store it. Do not add a fingerprint to an old record without checking that it was produced for those exact observations.

The replay list must contain at least the requested number of samples. Missing samples, incorrect asset IDs, stale or absent fingerprints, malformed schemas, invalid confidence and nonfinite numbers are errors. Empty claims are a valid narrative schema but cannot authorize a guarded decision. Supported claims may still be incomplete.

Live mode is API-only: pass a callable `live_fn(evidence_pack_dict, context)`. Context exposes the note, sample index and policy cost ratio, without evaluation truth. The record must match the same schema and evidence_id as replay. The callable can use a local or remote model; its credentials, third-party dependencies, network traffic and nondeterminism are the caller's responsibility. The package does not promise a live callable is offline. Adapter output is validated before decision use.

Raw hypotheses are not checked for linguistic entailment or causal plausibility. Only structured fields are verified. Canonical accepted facts are separately emitted for downstream use. The guardrail does not authenticate telemetry or establish that a registered alarm limit is appropriate for real equipment.

The `grounding` switch affects the deterministic template only. For replay, grounding has already occurred outside the pipeline; for live, the callable receives the full evidence pack for every setting. Therefore P1-versus-P2 grounding experiments cannot be transferred to live/replay by switching this flag alone. The B5 template scenario directly flips would-be act recommendations with probability 0.5; it is not evidence of real-model prompt sensitivity.

A digest detects content changes relative to its recorded value. A party able to edit all inputs and recompute every digest can create another consistent snapshot. This API does not sandbox a hostile Python callable, authenticate telemetry or provide a digital signature.


## Saved live records in 1.3.0

The external callable runs only during inference. Scoring and saving reconstruct all local verification, gate and decision fields from captured narratives; `verify-run` repeats these checks and compares CSV cells. A live snapshot can therefore pass local semantic reconstruction without contacting a provider. This does not attest where its narratives came from or reproduce a provider's generation behavior.

## Version 1.4.0

Live callbacks are still never reinvoked during scoring or run verification. The new strict audit parser also applies to saved live narratives. Trace/run schema 1.4 marks the changed logistic tail semantics; replay/evidence schema remains 1.2. See migration.md for the compatibility boundary.

## Replay snapshot validation in 1.5.0

Even when generation reexecution is disabled, verification requires a fixture snapshot exactly for replay adapters, validates the requested first N samples and compares their normalized narratives with the saved trace. Unused extra rows are outside the consumed-sample check. Direct evidence baselines need no asset-level samples but a replay run still supplies an object, possibly empty. Reconstruction metadata must agree with the adapter. These are local consistency checks and do not identify the original provider.

## Inference context in 1.6.0

The condition and note are captured in trace.inference_context. They are checked against the input snapshot at saving and verification for all adapters, including live. The live callable still receives note, sample and policy_cost_ratio; it is never reinvoked during local verification. A re-evaluation keeps the recorded condition and can change outcome labels and evaluation costs. Context checks prove internal consistency, not that a remote service consumed the claimed prompt.


## Managed sessions in 1.10.0

Use AdapterSession(provider, model_id="requested-alias", prompt_version="v1", max_calls=100, max_retries=1, timeout_seconds=30, max_elapsed_seconds=300, max_cost=10, cost_bound_per_call=.1). The provider returns AdapterResult(narrative, request_id, model_id, billed_cost); model_id here identifies the actual returned model. Requested and responded identifiers are stored separately, and unknown values remain null.

adapter-request-1 hashes the complete canonical evidence identity, logical context (note, zero-based sample, policy_cost_ratio), requested model and prompt version. Per-attempt timeout, deadline and idempotency_key are transport controls outside that logical request object. Save and both verification modes recompute the digest and bind the captured request to its evidence and inference context. These local hashes do not authenticate a remote service or prove what it executed.

A session is used serially; concurrent callers require external coordination. The session passes a stable request hash as idempotency_key across retries. The provider must implement deduplication; this wrapper cannot promise exactly-once execution or billing. Call limits and worst-case reservations include failed attempts. max_elapsed_seconds begins with the first request and covers subsequent calls, retry time and caller pauses. Each attempt receives the smaller of the per-call timeout and remaining session time. Callbacks must enforce deadlines; arbitrary Python callbacks are not forcibly interrupted. Late success is rejected; any validated returned bill is retained. A transport exception without a returned bill remains unknown.

Use session.audit_snapshot() or session.save_audit(path) in the caller's finally block to retain failed-batch accounting. Each attempted call records a stable sequence, request hash, retry ordinal, safe status/error code, reservation, optional confirmed bill and measured elapsed time when available. A transport failure with no returned bill remains unknown, never zero. Reserved_cost is a budget reservation, not the confirmed total. Confirmed_billed_cost sums known declarations; unknown_billing_attempts must be reconciled with the provider. The ledger contains neither raw evidence nor raw exceptions. Persistence remains explicit because the session has no default output path.

Provider exceptions are wrapped with a fixed safe message and suppressed implicit exception display. str, standard traceback.format_exc and logger.exception are regression-tested using synthetic markers. This controls standard display, not every exception object in process memory, application logger, provider SDK or external log. Structured-response errors are also categorized without quoting provider data. KeyboardInterrupt remains a cancellation signal.

Whole-fleet evidence and derived-value checks run before any call. A later provider/network failure can still occur after earlier paid calls; the session ledger preserves those attempts. No healthy/defer decision is substituted on failure. Live validation uses local mocks in this delivery and is not a real-model study.

## Version 1.11 billing bound stop

The wrapper checks a validated returned bill against the declared per-call bound before consulting the post-call clock, handling timeouts, retrying, decoding or checking response cancellation. A violation records response_rejected with adapter.cost_bound and sets cost_breached=true in the ledger snapshot. This session cannot call the provider again. There is no reset API: reconcile externally before deliberately creating a new session. This cannot prevent the provider from making the first excessive charge. A late response within its bound retains its known bill and may retry under the normal call and reservation budgets. Unknown charges remain unknown.

## Version 1.12 clock contract

The clock must be callable and return finite numeric readings within the shared numeric domain, nondecreasing throughout the session. Equal readings are valid. An invalid reading or ordinary clock exception raises adapter.clock, latches clock_failed=true, and prevents subsequent provider calls; no clock-error retry is made. Pre-call failures do not create attempts or reserve funds. Post-call failures reject the response, retain any validated bill and reservation, and leave unavailable elapsed time null. Error messages do not include raw clock exception text. The default remains time.monotonic; provider cooperation is still needed to enforce timeouts. Use a new session after correcting a failed clock.


## Version 1.13

Cancellation callback failures are sanitized as adapter.cancel_callback, including truth conversion. No retry is made; known post-call bills remain. Normal cancellation remains adapter.cancelled and KeyboardInterrupt propagates. This error does not permanently latch the session. Remaining time is budget minus elapsed duration. Absolute deadlines must advance the clock and may be rounded down to avoid enlarging the budget. Unrepresentable deadlines fail-stop with adapter.clock before attempts/reservations. A finite nondecreasing clock alone is insufficient for every positive timeout.
