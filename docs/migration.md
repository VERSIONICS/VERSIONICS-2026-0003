# Version 1.12

Adapter ledger schema adapter-ledger-1 adds clock_failed alongside cost_breached; strict-key clients must accept the additive field. No run/evidence schema changes. Invalid clocks now fail stopped instead of accepting a zero latency. Source fingerprints change: regenerate outputs or use the original source for prior runs. Release ZIP targets must be outside the source tree.

# Version 1.11

Adapter ledger schema remains adapter-ledger-1 with an additive cost_breached boolean. Clients enforcing exact keys must accept the new field. Billing-bound violations now permanently stop the session, including late responses; subsequent calls report adapter.cost_bound before any provider call. No reset method is offered. Research results must be regenerated for the new strict source identity; performance.json now receives structural and artifact consistency checks.

# Migrating from 1.8.0 to 1.10.0

- Trace/run and experiment schemas advance to 1.9. Evidence/fleet remain 1.2; the default generator remains 1.1.0. Use the recorded old release for old runs, or regenerate genuine inputs. Do not invent missing request records or relabel old hashes.
- Managed metadata replaces ambiguous model_id with requested_model_id and responded_model_id, and adds the canonical adapter-request-1 object. Old metadata does not contain enough information to reconstruct all historical requests. Old live snapshots must retain their original release and stated verification limits.
- Standard sweep artifacts must declare profile=standard-21 and contain the exact ordered 21-point grid. The command does not support custom subsets. Benchmark and analysis profiles are now fixed and cross-bound to raw rows and worked-run execution; do not reuse tables from another configuration.
- Human sensitivity retains a single inference event vector per seed/policy, bound to the main reference row. Only evaluation-dependent fields vary. Large integer conservation is exact.
- Risk review traces declare probability-distance-v2; extreme endpoint ties can change selection. Reexecute affected runs. Random review remains seeded-hash-v1. Asset-name ordering is no longer a substitute for a nonzero distance rounded away in binary64.
- All deterministic batch evidence is preflighted before provider calls. Session-ledger persistence is explicit in a finally block; unknown billing is not reported as zero. Request idempotency requires provider support.
- File replacement is atomic per target under a single-writer local contract. Partial earlier example copies may remain. Power-loss durability, concurrent writers and automatic resume are not claimed.
- Opt-in experimental generator 2.0.0-experimental, arrival-1, calibration-1 and queue-1 have independent identities and tests. They are not silent changes to the original benchmark. See the research protocol for modeled assumptions and external validation still required.
- All 267 inherited test methods remain. One R8 assertion reads the now-explicit responded_model_id while preserving its expected model value. New R9 and research cases add mutation, fault and event-contract coverage.

# Migrating from 1.7.0 to 1.8.0

- Default run and sweep policy changes to P4V2 (support-v2). Explicit P4 retains majority-v1 for paired comparisons. Do not silently rename old P4 outcomes. RISK_V2/RANDOM_V2 carry an explicit reference_policy=P4V2 budget identity; old comparator names still refer to P4.
- Trace/run schema is now 1.8: gate diagnostics, full-precision confidence, optional adapter metadata and budget-reference identity change serialized records. Regenerate from original inputs with the chosen policy or use the original release for old snapshots. Evidence/fleet 1.2 and generator 1.1.0 remain unchanged.
- All cost-sensitive actions use a stable severity/log-cost comparison. q remains a display statistic. P4 is therefore a legacy authorization comparator in corrected 1.8.0 code, not byte-exact 1.7.0 replay.
- Score schemas reject booleans, illegal nulls, invalid proportions/counts and inconsistent denominators. Legal integral real representations normalize to floats for real fields; count fields remain integers. Aggregation accepts raw rows, not summary means.
- Successful inference returns supported derived numeric values. Extremely large accepted raw observations may fail early with derived_severity; values are never clipped.
- prepare_scoring exposes an immutable snapshot for evaluation grids. It does not update when caller records, labels or observations mutate. Recreate it explicitly for new evaluation data.
- Main benchmarks now have 840 rows, human sensitivity 1,440, P4V2 diagnostic 42, supplemental cost grid 240 and fixed-threshold grid 120. Paired differences use P4V2 as the minuend. New experiment verifiers distinguish file hashes from recomputed statistical semantics.
- generate/examples refuse replacement unless --overwrite is explicit. run refuses unusable destinations before inference. Ctrl-C exits 130; incomplete staged directories are never marked complete.
- Historical test methods are retained, with explicit default-policy, policy-count and metric-fixture migrations documented by validation/TEST_METHOD_MAP.json. New regressions check independent numerical references and metamorphic properties.

# Migrating from 1.6.0 to 1.7.0

- Built-in labels denote their actual presets. Explicit mismatching configurations under P1/P2/P3/P4/A1/A2 are rejected, as are custom configurations named P5/P6/HUMAN/RISK/RANDOM. Use a distinct custom name. An omitted name with a custom configuration becomes CUSTOM; the omitted-name default without a configuration remains P4. Score with the recorded name.
- Verification requires both the recorded software version and the hash of installed core Python sources, in both reexecution modes. Use the exact earlier source to verify earlier snapshots, or regenerate from original inputs. Editing version or hash fields is not migration or authentication. Live provider calls remain prohibited during verification.
- Count-based stable summation replaces per-record cost accumulation. The modeled cost equation and all policy/generator defaults are unchanged; tiny differences in floating-point sensitivity outputs are disclosed in the numerical comparison.
- Trace/run schema remains 1.6, evidence/fleet schema remains 1.2, and generator version remains 1.1.0. This release changes semantic validation and arithmetic without adding record fields. All 216 previous core methods are retained, with one custom-policy naming adaptation that preserves its altered-record rejection; all 40 optional plotting checks are unchanged; 22 core cases are added.

# Migrating from 1.5.0 to 1.6.0

- Trace/run schema is 1.6 because inference context is now part of every decision. Re-run original inputs with this release; an edited schema label cannot reconstruct missing context. Evidence/fleet schema 1.2 and generator 1.1.0 are unchanged. Replay narrative fixtures remain usable when their genuine evidence identity matches.
- Scores retain the original trace condition. Evaluation container metadata can no longer relabel a generated decision set. Outcome-label changes and repricing remain supported. Saving requires the original inference context and policy cost; verification checks them without invoking a live callable. Mixing contexts or inference policy costs is refused.
- Aggregation canonicalizes typed finite JSON scalar group identities and sorts within groups by fleet seed; paired bootstrap contrasts use sorted fleet seeds too. The resampling count, random seed and percentile positions are unchanged.
- Public plotting requires complete sweep identity and the declared grid. Legacy full benchmark tables are supported through the documented inferred grid; identity-free coordinate tables are no longer public publication inputs. Shuffled complete tables draw the same curves. Nullable cost intervals are rendered individually at their actual endpoints.
- One earlier B2 regression is adapted for intentionally different condition metadata; all original remaining-field comparisons remain. No previous test method is removed.

# Migrating from 1.4.0 to 1.5.0

- Run/decision schemas advance to 1.5 because stale-channel P1 decisions can change. Evidence/fleet formats remain 1.2; the generator remains 1.1.0. Use the recorded release for older runs, or regenerate from genuine original inputs. Relabeling a schema is not migration.
- The ungrounded template now uses only readings within the declared inclusive window. A channel with no in-window reading produces no channel claims; research controls still can issue unsupported recommendations.
- Evidence validation checks counts, bounds, units, unique ordered observations, recomputed telemetry facts, coverage and missing-fact fields. Rehashing inconsistent fields no longer makes them acceptable. Register/history summaries are locally shape-checked and require a supplied fleet for source-value binding. This is not authentication.
- `verify_run(..., reexecute=False)` still validates replay fixture presence and the exact normalized first N consumed samples, and checks the declared reconstruction mode. Extra unused fixture entries remain permissible. Direct evidence baselines consume no replay samples. Live providers are never called during verification.
- `aggregate` requires each row to include `fleet_seed` and permits one row per seed within each complete group. A seed may occur in different groups. Null metrics remain excluded from that metric's valid-fleet count; finite metric values are required.
- Figures validate the plotted tables even without a parent manifest. Cost must be finite and nonnegative; interval endpoints must be both null or ordered nonnegative numbers. Summary groups and CSV headers must be unique. Conditional error must be in [0,1] when coverage is positive, and blank at zero coverage. Output staging is discarded on rejection. Parent schema 1.3/1.4/1.5 manifests remain supported for figure linkage.
- Canonical means use three decimal places and slopes use four before severity calculation. This existing quantization is now explicit; coefficients and rounding behavior did not change.
- All 163 prior core tests remain byte-identical. There are 32 new core tests and ten additional optional plotting tests.

# Migrating from 1.3.0 to 1.4.0

- Decision traces, run manifests and newly generated publication manifests use schema 1.4. Evidence/fleet schemas remain 1.2 and the generator/random streams remain 1.1.0. The logistic tail repair can change extreme-input decisions, so old saved runs must use their recorded release or be regenerated from original inputs; editing the schema field is not migration.
- `score_run(records, fleet, pipeline)` now rejects any label differing from the validated execution or RISK/RANDOM transform. Use the recorded custom name for custom executions and P5 for explicit fixed-threshold variants. Relabeling outcomes and repricing evaluation remain supported.
- Audit JSONL rejects duplicate keys at every depth, blank lines, non-object rows, nonfinite constants and overflowing numeric tokens. One JSON object per physical line is required; LF/CRLF and surrounding whitespace remain accepted.
- `sweep` requires a new/empty destination and adds input_snapshot.json, config.json and sweep_manifest.json beside its 21-row CSV. Reusing a run or previous sweep directory is intentionally refused before inference. Caught failures do not publish partial results.
- Figures verify a present schema-1.3/1.4 benchmark manifest's checksum, completion, plotted-input hashes and configuration digest. Other benchmark files are outside this check. Unlinked inputs are allowed but explicitly recorded as `absent`; malformed or inconsistent existing parents are never ignored. Coverage axes span [0,1].
- The logistic score has no artificial ±30 clamp. Ordinary-range arithmetic is retained; the negative tail uses an overflow-safe equivalent expression. Finite precision still bounds representable probabilities. This is not a calibration update.
- Two prior test fixtures changed to satisfy earlier rejection and separate sweep destinations; their original assertions remain. No test was deleted. New core and optional figure checks cover the repaired boundaries.

# Migrating from 1.2.0 to 1.3.0

- Decision traces and run manifests use schema 1.3. Fleet and evidence schemas remain 1.2; the generator and random streams remain 1.1.0. Verify old saved runs with their recorded release or regenerate from original inputs. Changing a schema label is not a migration.
- Scoring, saving and verification rebuild every deterministic decision field from captured narratives and evidence, including live adapters, without invoking a provider. Valid re-evaluation labels and prices remain independent of inference. Public APIs reject undeclared edits to decisions, priorities, facts, flags, gate outputs or verification fields.
- Use `fixed_threshold_variant(original_p5_records, threshold)` for a declared offline threshold sweep. It keeps a reconstructable parent digest, preserves missing-evidence abstention and can itself be saved and verified. Matched-budget transformations continue to require original P6 records.
- Verification distinguishes file hashes, deterministic semantics, CSV consistency, score consistency and generation reexecution. Live results report `saved_narratives_exact`; provider generation is `not_reexecuted`. With `reexecute=False`, local semantic and CSV checks still run.
- CSV comparison uses the exact ordered header and canonical string cells. LF/CRLF and standard quoting may differ. Blank cells encode nulls; booleans are `True`/`False`. Alternative numeric spellings, extra or duplicate headers, row reordering and changed cells are rejected even with consistent file checksums.
- Least-squares slopes subtract the first integer cycle before floating-point centering and use stable summation. Common valid cycle translations now preserve slopes and decisions. This does not calibrate sensor data or validate arbitrary numerical models.
- Benchmark, figure and supplemental-analysis destinations must be new or empty. Complete outputs are staged and committed together. A caught failure can be retried into the same absent/empty target; there is no automatic resume. Abrupt termination may leave a hidden staging directory. The contract assumes one writer and does not promise power-loss durability.
- `benchmark_manifest.json` covers core experiment files. Separate figure and analysis manifests cover optional subsequent artifacts. Figures bind their three data/configuration inputs and the parent benchmark manifest, when available. Use a new figure directory for another render.

The following historical notes describe earlier migrations, not the current run schema.

# Migrating from 1.1.0 to 1.2.0

- Evidence and run schemas are now 1.2. Evidence snapshots include the in-window telemetry and settings. Fingerprints cover the full serialized snapshot, including coverage and missing-fact fields. Recreate replay fixtures from their genuine source observations; do not relabel an old fixture with a new digest.
- Verification results carry the exact verified narrative and its digest. A gate requires that current narrative and recomputes its verification. After optional regeneration, use the returned `verified_narrative` as the current narrative, retaining its actual adapter identity. The old input narrative cannot be paired with a regenerated result.
- Score records must satisfy the versioned trace contract and match the evaluation observations and decision time. Changing outcome labels, urgency or evaluation costs remains possible for separate evaluations. Passing a different observation snapshot is rejected.
- Numbers must be finite and have magnitude <= 1e100; integer fields have an upper bound of 2**53-1. These are computational bounds, not equipment limits.
- Run output directories must be new or empty. Save failures do not publish a partial run. A completed run binds all output hashes and actual parameters. The manifest now records human-error, charge, capacity and delay assumptions.
- `pdmguard verify-run DIRECTORY` checks exact file and decision consistency. Template, replay and matched-budget records are reconstructed. A live callable is not reexecuted; this limitation is stated in the verification result.
- `budget_baseline` accepts original P6 records and records the selection method, seed, count, selected flags and source actions. Previously modified baselines are refused.
- The abstention sweep adds 1.0. Undefined error is still omitted from the error panel; its valid modeled cost is included in the cost panel.
- Generator streams remain at 1.1.0. The main 660 rows and original sensitivity rows can therefore be compared directly across these versions. Evidence IDs and trace schemas intentionally change.

# Migrating from 1.0.1 to 1.1.0

- `build_evidence` requires `decision_cycle`. Window length is now elapsed cycle units, rather than the last count of distinct observed cycles.
- Optional truth fields in Asset can be omitted for inference. `run_pipeline` returns no truth or urgency; `score_run` reads evaluation labels separately.
- Fleet.cost_ratio is the evaluation consequence. Set Fleet.policy_cost_ratio explicitly; None denotes unknown policy cost. Legacy B4 files with null evaluation cost require a genuine evaluation ratio before scoring.
- Narratives require evidence_id. Regenerate or recapture fixtures against the new time-bounded evidence packs. A request for three samples cannot use a one-record fixture.
- All narrative presets honor the requested sample count. P1/P2 use a majority recommendation with an act tie-break. P3/P4/A1/A2 recompute decisions from canonical facts; the primary sample must cover all critical facts. Mandatory abstention persists with optional escalation disabled.
- Infinite costs and all nonfinite JSON values are refused. Missing values use JSON null with explicit semantics.
- PDI follows standard tau-b and is null when undefined. Input and output CHR, selective risk, priority coverage and escalation composition have distinct fields. Old numeric results must not be carried forward.
- Generator random streams and identifiers changed. B2 is a paired negative control, B3 is a paired temperature intervention, and B4 evaluation costs stay fixed. Paper fleet seeds are 2001–2010 and narrative seed is 0.
- Source and wheel builds use pinned setuptools and wheel. There is no claimed public package-index publication. Use the supplied wheel and test it in a clean environment.
- The 46 inherited test cases are retained. Tests that asserted the former NaN/infinite-cost behavior, implicit current time, short replay acceptance or unverified recommendation agreement were updated to the new contracts. The 26 new tests exercise the concrete audit failures.


## Version 1.13

No record schema or default decision policy changes. Callback exceptions now raise adapter.cancel_callback rather than raw pre-call exceptions or generic post-call format errors. Unrepresentable clock/timeout combinations fail with adapter.clock before reserving cost. Performance summaries with contradictory aggregate timing are rejected.
