"""Raw evaluation domains; aggregated count means are deliberately separate."""
import math
from .validation import fail, integer, number, string
from .synth import BIAS_CONDITIONS

COUNTS = frozenset(('n_assets', 'false_alarms', 'misses', 'escalations',
    'escalated_failures', 'escalated_healthy', 'n_failures', 'queued_cases'))
RATES = frozenset(('chr', 'chr_input', 'chr_output', 'dfr', 'selective_error',
    'priority_coverage', 'coverage', 'autonomous_recall', 'critical_missing_rate',
    'human_false_negative_rate', 'human_false_positive_rate'))
NULLABLE = frozenset(('chr', 'chr_input', 'chr_output', 'selective_error',
    'pdi', 'autonomous_recall', 'human_capacity'))
NONNEGATIVE = frozenset(('cost', 'oracle_cost', 'dcr', 'expected_missed_failures',
    'escalation_cost', 'queue_delay_cost'))
SCORE_FIELDS = COUNTS | RATES | NONNEGATIVE | {
    'pipeline', 'bias', 'pdi', 'evaluation_cost_ratio', 'human_capacity'}


def finite(value, path, low=None, high=None):
    # Computed costs can exceed the raw-input envelope; they must remain finite.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        fail(path, 'expected finite non-boolean number')
    try: valid = math.isfinite(value)
    except OverflowError: valid = False
    if not valid: fail(path, 'expected finite number')
    if low is not None and value < low or high is not None and value > high:
        fail(path, f'must lie in [{low}, {high}]')
    return value


def validate_metrics(row, path='score', complete=False):
    if not isinstance(row, dict): fail(path, 'expected object')
    if complete and set(row) != SCORE_FIELDS:
        fail(path, 'unexpected score fields: missing=' + repr(sorted(SCORE_FIELDS-set(row)))
             + ', extra=' + repr(sorted(set(row)-SCORE_FIELDS)))
    for field in SCORE_FIELDS & row.keys():
        v = row[field]; loc = path + '.' + field
        if v is None:
            if field not in NULLABLE: fail(loc, 'null is not allowed')
            continue
        if field in COUNTS or field == 'human_capacity': integer(v, loc, 1 if field == 'n_assets' else 0)
        elif field in RATES: finite(v, loc, 0, 1)
        elif field in NONNEGATIVE: finite(v, loc, 0)
        elif field == 'pdi': finite(v, loc, 0, 2)
        elif field == 'evaluation_cost_ratio': number(v, loc, positive=True)
        elif field == 'pipeline': string(v, loc)
        elif field == 'bias':
            if not isinstance(v, str) or v not in BIAS_CONDITIONS: fail(loc, 'unknown condition')
    def has(*names): return all(k in row for k in names)
    def equal(field, expected):
        matches=(row[field]==expected) if field in COUNTS else (
            row[field] is not None and math.isclose(row[field], expected, rel_tol=1e-12, abs_tol=1e-15))
        if not matches:
            fail(path+'.'+field, 'inconsistent with event counts or denominator')
    if has('n_assets'):
        n = row['n_assets']
        for k in COUNTS - {'n_assets'}:
            if k in row and row[k] > n: fail(path+'.'+k, 'exceeds n_assets')
        if has('escalations','coverage'): equal('coverage', (n-row['escalations'])/n)
        if has('false_alarms','misses'):
            errors = row['false_alarms']+row['misses']
            if errors > n-row.get('escalations',0): fail(path+'.false_alarms', 'errors exceed autonomous cases')
            if has('dfr'): equal('dfr', errors/n)
            if has('selective_error','escalations'):
                covered = n-row['escalations']
                if covered: equal('selective_error', errors/covered)
                elif row['selective_error'] is not None: fail(path+'.selective_error', 'must be null at zero coverage')
        if has('cost','dcr'): equal('dcr', row['cost']/n)
    if has('escalated_failures','escalated_healthy','escalations'):
        equal('escalations', row['escalated_failures']+row['escalated_healthy'])
    if has('n_failures','misses','escalated_failures','autonomous_recall'):
        nf = row['n_failures']; remaining = nf-row['misses']-row['escalated_failures']
        if remaining < 0: fail(path+'.n_failures', 'inconsistent failure counts')
        if nf: equal('autonomous_recall', remaining/nf)
        elif row['autonomous_recall'] is not None: fail(path+'.autonomous_recall', 'must be null without failures')
    if has('chr','chr_input') and row['chr'] != row['chr_input']: fail(path+'.chr', 'must equal chr_input')
    if complete:
        queued=max(0,row['escalations']-row['human_capacity']) if row['human_capacity'] is not None else 0
        equal('queued_cases',queued)
        equal('expected_missed_failures',row['misses']+row['escalated_failures']*row['human_false_negative_rate'])
        expected=math.fsum((row['false_alarms'],row['misses']*row['evaluation_cost_ratio'],
            row['escalations']*row['escalation_cost'],
            row['escalated_failures']*row['evaluation_cost_ratio']*row['human_false_negative_rate'],
            row['escalated_healthy']*row['human_false_positive_rate'],queued*row['queue_delay_cost']))
        equal('cost',expected);equal('oracle_cost',0.)
        if row['false_alarms']+row['escalated_healthy']>row['n_assets']-row['n_failures']:
            fail(path+'.false_alarms','inconsistent healthy counts')
    return row


def normalized_score(row, path='score'):
    validate_metrics(row, path, complete=True)
    # Valid integral real representations compare equally; bool never reaches here.
    return {k: (float(v) if v is not None and k not in COUNTS | {'human_capacity','pipeline','bias'} else v)
            for k,v in row.items()}
