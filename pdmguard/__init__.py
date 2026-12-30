"""PDMGuard 1.9 research prototype with strict structured evidence contracts."""
__version__ = "1.13.0"
from .synth import Asset, Reading, Fleet, generate_fleet, BIAS_CONDITIONS, without_labels
from .evidence import Fact, EvidencePack, build_evidence, Claim, Narrative, narrate
from .guard import verify_narrative, gate, act_threshold
from .pipeline import run_pipeline, score_run, kendall_tau, PIPELINES, PipelineConfig, budget_baseline, fixed_threshold_variant, prepare_scoring, PreparedEvaluation
from .validation import ContractError
