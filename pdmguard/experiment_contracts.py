"""Versioned experiment profiles shared by producers and verifiers."""
from . import __version__
from .pipeline import PIPELINES
from .evidence import ACT_SEVERITY
from .validation import integer,fail


def benchmark_config(seeds,n_assets,narrative_seed):
    integer(n_assets,'n_assets',1);integer(narrative_seed,'narrative_seed')
    if not isinstance(seeds,list) or not seeds:fail('fleet_seeds','expected nonempty list')
    for seed in seeds:integer(seed,'fleet_seed')
    if len(set(seeds))!=len(seeds):fail('fleet_seeds','expected unique seeds')
    return {'software_version':__version__,'schema_version':'1.9','fleet_seeds':seeds,'narrative_seed':narrative_seed,
            'n_assets':n_assets,'cycles':40,'split':'test','development_seed':1001,'development_split':'development',
            'threshold':ACT_SEVERITY,'threshold_origin':'inherited fixed design constant; not fitted on these tests',
            'samples':3,'window':12,'min_points':6,'max_age':2,'abstain_below':.72,
            'evaluation_cost_ratio':10.,'human_review_cost':.25,'human_fn':0.,'human_fp':0.,
            'ci':'2000 percentile bootstrap resamples of fleet-level values; seed 8011; 2.5 to 97.5 percentiles',
            'adapter':'template','hallucination_rate':.22,'number_error_rate':.10,
            'aggregation_order':'ascending fleet_seed within each group and paired contrast',
            'policies':list(PIPELINES)+['RISK','RANDOM','RISK_V2','RANDOM_V2'],
            'plot_policies':['P3','P4','P4V2','P5','HUMAN','RISK_V2'],
            'coverage_sweep':{'pipeline':'P4V2','fleet_seed':seeds[0],'biases':['none','B3'],
                              'abstain_below':[i*.05 for i in range(21)]}}


def analysis_config():
    return {
        'seeds': list(range(2001, 2011)), 'n_assets': 120, 'split': 'test',
        'narrative_seed': 0, 'samples': 3, 'target_prevalences': [.3, .05],
        'policy_and_evaluation_ratios': [1., 2., 10.],
        'severity_thresholds': [8., 10., 13., 20., 40., 80.],
        'probability_calibration': 'none; heuristic q retained; no optimality claim',
        'threshold_selection': 'none; default 13 remains an inherited design constant',
        'grid_rows': 240, 'threshold_rows': 120}
