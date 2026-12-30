"""Strict fixed-profile research replay. Timing measurements are not reproduced."""
import tempfile
from pathlib import Path, PurePosixPath
from .validation import load_json, digest, fail
from .run_io import source_hash, file_hash, verify_run
from .artifacts import _same, _csv
from . import __version__


def verify_research(directory):
    from . import research
    root=Path(directory);m=load_json(root/'research_manifest.json')
    if m.get('status')!='complete' or m.get('software_version')!=__version__ or m.get('core_source_sha256')!=source_hash():fail('research.identity','source/version/status mismatch')
    if m.get('producer_sha256')!=file_hash(research.__file__):fail('research.producer','producer mismatch')
    if m.get('manifest_sha256')!=digest({k:v for k,v in m.items() if k!='manifest_sha256'}):fail('research.manifest','digest mismatch')
    actual={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and p.name!='research_manifest.json'}
    if actual!=set(m['files']):fail('research.files','missing or additional files')
    for rel,h in m['files'].items():
        p=PurePosixPath(rel)
        if p.is_absolute() or '..' in p.parts or '\\' in rel:fail('research.path','unsafe path')
        target=root/rel
        if target.is_symlink() or any(x.is_symlink() for x in target.parents):fail('research.path','symlink')
        if file_hash(target)!=h:fail('research.hash',rel)
    from .performance import validate_performance
    performance_check=validate_performance(root)
    # Full deterministic reexecution covers all sample counts and every policy,
    # observations, frozen fitting, metrics, denominators and paired summaries.
    with tempfile.TemporaryDirectory() as tmp:
        ref=Path(tmp)
        research.ablation(ref);research.overlap_calibration(ref);research.event_diagnostics(ref)
        expected={p.name for p in ref.iterdir()}
        for p in ref.glob('*.json'):
            a=load_json(root/p.name);b=load_json(p)
            if p.name=='sample_ablation.json':
                for row in a:
                    t=row.get('inference_seconds')
                    from .validation import number
                    number(t,'inference_seconds',low=0)
                a=[{k:v for k,v in x.items() if k!='inference_seconds'} for x in a]
                b=[{k:v for k,v in x.items() if k!='inference_seconds'} for x in b]
            elif p.name=='sample_ablation_summary.json':
                rows=load_json(root/'sample_ablation.json')
                for row in a:
                    _same(row['inference_seconds'],research.stats([x['inference_seconds'] for x in rows if x['samples']==row['samples']]),'timing summary')
                a=[{k:v for k,v in x.items() if k!='inference_seconds'} for x in a]
                b=[{k:v for k,v in x.items() if k!='inference_seconds'} for x in b]
            _same(a,b,'research.'+p.name)
        for stem in ('sample_ablation','overlap_results'):_csv(root,stem+'.csv',load_json(root/(stem+'.json')))
    profiles=[(12,1),(12,3),(12,5),(48,3),(120,3)]
    for n,s in profiles:verify_run(root/f'profile_run_{n}_{s}')
    allowed=expected|{'performance.json'}|{p.relative_to(root).as_posix() for n,s in profiles for p in (root/f'profile_run_{n}_{s}').iterdir() if p.is_file()}
    if actual!=allowed:fail('research.schema','unexpected file set')
    return dict(valid=True,performance_consistency=performance_check,hash_integrity='passed',statistical_semantics='passed',inference_replay='all 30 ablation and 60 overlap policy rows; five profile runs; arrival and queue replay',manifest_files_verified=len(actual),source_sha256=source_hash(),unverified=['wall-clock timings and peak memory are recorded observations, not reproducible performance guarantees','external data, providers, operators and remote CI'])
