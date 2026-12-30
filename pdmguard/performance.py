"""Structural and artifact consistency checks, not timing authentication."""
import math
from pathlib import Path
from .validation import load_json, load_jsonl, integer, number, string, fail, digest

PROFILES=((12,1),(12,3),(12,5),(48,3),(120,3))
PHASES=('evidence_build','inference_including_evidence','record_validation',
        'score_full_validation','prepare_scoring','prepared_score_only',
        'kendall_only','serialization_save_with_validation','verification_reexecution')

def validate_performance(root):
    root=Path(root); value=load_json(root/'performance.json')
    if not isinstance(value,dict) or set(value)!={'measurements','repeats','scope','environment','algorithm'}:
        fail('performance.schema','unexpected fields')
    integer(value['repeats'],'performance.repeats',1)
    if value['repeats']!=1:fail('performance.repeats','fixed profile requires one observation')
    for key in ('scope','algorithm'):string(value[key],'performance.'+key)
    env=value['environment']
    if not isinstance(env,dict) or set(env)!={'python','system'}:fail('performance.environment','unexpected fields')
    for key,v in env.items():string(v,'performance.environment.'+key)
    rows=value['measurements']
    if not isinstance(rows,list) or len(rows)!=len(PROFILES):fail('performance.profiles','expected five profiles')
    from .synth import generate_fleet
    for row,(n,s) in zip(rows,PROFILES):
        if not isinstance(row,dict) or set(row)!=set(PHASES)|{'n_assets','samples','elapsed_seconds','peak_traced_bytes','artifact_bytes'}:
            fail('performance.row','unexpected fields')
        for key in ('n_assets','samples','peak_traced_bytes','artifact_bytes'):integer(row[key],'performance.'+key)
        if (row['n_assets'],row['samples'])!=(n,s):fail('performance.profiles','wrong or reordered configuration')
        for key in PHASES+('elapsed_seconds',):number(row[key],'performance.'+key,low=0)
        total=row['elapsed_seconds']
        # Permit rounding only; these durations were measured inside the total span.
        for phase in PHASES:
            duration=row[phase]
            if duration>total and not math.isclose(duration,total,rel_tol=1e-9,abs_tol=1e-9):
                fail('performance.timing','phase duration exceeds total elapsed time')
        phase_total=math.fsum(row[phase] for phase in PHASES)
        if phase_total>total and not math.isclose(phase_total,total,rel_tol=1e-9,abs_tol=1e-9):
            fail('performance.timing','sum of sequential timing intervals exceeds total elapsed time')
        run=root/f'profile_run_{n}_{s}'
        if row['artifact_bytes']!=sum(p.stat().st_size for p in run.iterdir() if p.is_file()):
            fail('performance.artifact_bytes','does not match recorded run files')
        snapshot=load_json(run/'input_snapshot.json')
        if digest(snapshot)!=digest(generate_fleet(n_assets=n,seed=2011).as_dict()):
            fail('performance.input','does not match fixed profiling fleet')
        records=load_jsonl(run/'audit.jsonl')
        if len(records)!=n or any(r['requested_samples']!=s for r in records):
            fail('performance.samples','does not match profiling records')
    return {'structural_consistency':'passed','measurement_authenticity':'not established'}
