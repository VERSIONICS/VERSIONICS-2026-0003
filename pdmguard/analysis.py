"""Supplemental analyses using the installed 1.10.0 public API.

Run from any directory after installing the supplied wheel:
  python analysis/policy_sensitivity.py --out policy_sensitivity
These descriptive sweeps do not select or calibrate the default policy.
"""
import argparse
import json
import sys
from pathlib import Path
source_root=Path(__file__).resolve().parents[1]
if (source_root/'pdmguard/__init__.py').is_file():sys.path.insert(0,str(source_root))
from pdmguard.synth import generate_fleet
from pdmguard.pipeline import run_pipeline, score_run, fixed_threshold_variant
from pdmguard.benchmark import aggregate
from pdmguard.cli import _rows_to_csv, write_json
from pdmguard.outputs import atomic_directory
from pdmguard.run_io import file_hash
from pdmguard.validation import digest


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', default='paper_results/policy_sensitivity')
    args = parser.parse_args(argv)
    with atomic_directory(args.out) as root:
        _analyze(root)


def _analyze(root):
    grid, sweep = [], []
    for seed in range(2001, 2011):
        for bias in ('none', 'B1'):
            for ratio in (1., 2., 10.):
                fleet = generate_fleet(seed=seed, bias=bias, cost_ratio=ratio, split='test')
                for pipeline in ('P4', 'P4V2', 'P5', 'P6'):
                    records = run_pipeline(fleet, pipeline=pipeline, samples=3, seed=0)
                    grid.append(dict(fleet_seed=seed, policy_cost_ratio=ratio,
                                     target_prevalence=.05 if bias == 'B1' else .3,
                                     **score_run(records, fleet, pipeline).as_dict()))
        for bias in ('none', 'B3'):
            fleet = generate_fleet(seed=seed, bias=bias, split='test')
            original = run_pipeline(fleet, pipeline='P5', seed=0)
            for threshold in (8., 10., 13., 20., 40., 80.):
                records = fixed_threshold_variant(original,threshold)
                sweep.append(dict(fleet_seed=seed, severity_threshold=threshold,
                                  **score_run(records, fleet, 'P5').as_dict()))
    _rows_to_csv(grid, root/'prevalence_cost_grid.csv')
    write_json(root/'prevalence_cost_grid.json',grid)
    _rows_to_csv(sweep, root/'severity_threshold_sweep.csv')
    write_json(root/'severity_threshold_sweep.json',sweep)
    write_json(root/'prevalence_cost_summary.json', aggregate(grid, ('bias', 'pipeline', 'policy_cost_ratio')))
    write_json(root/'severity_threshold_summary.json', aggregate(sweep, ('bias', 'severity_threshold')))
    from .experiment_contracts import analysis_config
    write_json(root/'analysis_config.json',analysis_config())
    write_json(root/'input_manifest.json',analysis_inputs())
    from .artifacts import producer_identity
    from . import __version__
    manifest={**producer_identity(__file__),'software_version':__version__,
              'configuration_sha256':digest(json.loads((root/'analysis_config.json').read_text())),
              'status':'complete','schema_version':'1.9',
              'files':{p.name:file_hash(p) for p in sorted(root.iterdir()) if p.is_file()}}
    manifest['manifest_sha256']=digest(manifest)
    write_json(root/'analysis_manifest.json',manifest)
    print(json.dumps({'grid_rows': len(grid), 'threshold_rows': len(sweep)}))





def analysis_inputs():
    entries=[]
    for seed in range(2001,2011):
        for bias,ratios in [('none',(1.,2.,10.)),('B1',(1.,2.,10.)),('B3',(10.,))]:
            for ratio in ratios:
                f=generate_fleet(seed=seed,bias=bias,cost_ratio=ratio,split='test')
                entries.append(dict(seed=seed,bias=bias,cost_ratio=ratio,asset_ids=list(f.by_id()),input_sha256=digest(f.as_dict()),failures=sum(a.needs_maintenance for a in f.assets)))
    return dict(schema_version='analysis-input-1',inputs=entries)

if __name__ == '__main__':main()
