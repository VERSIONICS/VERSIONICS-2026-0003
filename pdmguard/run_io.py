"""Consistent run snapshots, atomic publication and local content verification."""
import hashlib
import json
import csv
import io
import shutil
import tempfile
from dataclasses import asdict,is_dataclass
from pathlib import Path
from . import __version__
from .validation import digest,canonical_json,load_json,load_jsonl,fail,validate_fleet
from .records import validate_records
from .evidence import evidence_from_dict, _decode
from .pipeline import run_pipeline,score_run,budget_baseline,PipelineConfig,fixed_threshold_variant,inference_context,budget_policy

EVALUATION_KEYS=('evaluation_cost_ratio','escalation_cost','human_false_negative_rate',
                 'human_false_positive_rate','human_capacity','queue_delay_cost')
DECISION_COLUMNS=('asset_id','evidence_id','decision_cycle','decision','confidence','priority',
                  'claims','unsupported','retained_claims','residual_unsupported','escalated',
                  'missing_critical','requested_samples','effective_samples','reason','threshold',
                  'policy_cost_ratio','cost_assumption')


def file_hash(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_hash():
    """Fingerprint the installed core Python sources, excluding tests/examples."""
    source=Path(__file__).parent
    return digest({p.name:p.read_text(encoding='utf-8') for p in sorted(source.glob('*.py'))})


def _reconstruct(fleet,parameters,fixtures,budget=None,transform=None):
    params=dict(parameters)
    if params.get('config') is not None:params['config']=PipelineConfig(**params['config'])
    rows=run_pipeline(fleet,fixtures=fixtures,**params)
    if budget is not None:rows=budget_baseline(rows,**budget)
    if transform is not None:rows=fixed_threshold_variant(rows,transform['threshold'])
    return rows


def _transform_settings(records):
    trace=records[0]['trace']
    budget={k:trace['budget'][k] for k in ('budget','method','seed','reference_policy')} if 'budget' in trace else None
    transform={k:trace['transform'][k] for k in ('kind','threshold')} if 'transform' in trace else None
    return budget,transform


def _verify_decision_csv(path,records):
    """Compare ordered cells, allowing standard quoting and LF/CRLF differences."""
    expected=io.StringIO(newline='')
    writer=csv.DictWriter(expected,fieldnames=DECISION_COLUMNS)
    writer.writeheader()
    for record in records:writer.writerow({k:record[k] for k in DECISION_COLUMNS})
    expected.seek(0)
    try:
        with open(path,newline='',encoding='utf-8') as fh:
            actual=list(csv.reader(fh,strict=True))
        if actual!=list(csv.reader(expected,strict=True)):
            fail('decisions.csv','headers, row order or cells differ from canonical audit records')
    except (csv.Error,UnicodeError) as exc:
        fail('decisions.csv','invalid UTF-8 CSV: '+str(exc))


def save_run(fleet,records,out,parameters,fixtures=None,score=None):
    from .cli import write_json,_rows_to_csv
    validate_fleet(fleet);validate_records(records,fleet)
    if not isinstance(parameters,dict):fail('parameters','expected object')
    execution=records[0]['trace']['execution']
    if canonical_json(records[0]['trace']['inference_context'])!=canonical_json(inference_context(fleet)):
        fail('records.inference_context','does not match input snapshot')
    if any(r['trace']['execution']!=execution for r in records):fail('records','mixed executions')
    for key,value in parameters.items():
        value=asdict(value) if is_dataclass(value) else value
        if key not in execution or canonical_json(value)!=canonical_json(execution[key]):
            fail('parameters.'+key,'does not match recorded execution')
    adapter=execution['adapter']
    if (adapter=='replay')!=(fixtures is not None):fail('fixtures','required for replay and prohibited otherwise')
    budget,transform=_transform_settings(records)
    if any(r['policy_cost_ratio']!=fleet.policy_cost_ratio for r in records):
        fail('records','saved inference policy differs from input snapshot')
    if adapter!='live' and _reconstruct(fleet,execution,fixtures,budget,transform)!=records:
        fail('records','decisions do not reconstruct from the supplied inputs and parameters')
    evaluation=None
    score_value={'status':'unavailable','reason':'effectiveness score not supplied'}
    if score is not None:
        from .metrics import normalized_score
        score_value=normalized_score(score.as_dict())
        expected_pipeline=budget_policy(budget) if budget else execution['pipeline']
        if score_value.get('pipeline')!=expected_pipeline:fail('score.pipeline','does not match recorded policy')
        evaluation={k:score_value[k] for k in EVALUATION_KEYS}
        evaluation['pipeline']=score_value['pipeline']
        if normalized_score(score_run(records,fleet,**evaluation).as_dict())!=score_value:fail('score','does not match records and evaluation assumptions')
    root=Path(out)
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        fail('out','must be a new or empty directory; previous runs are not overwritten')
    manifest={'schema_version':'1.9','software_version':__version__,
              'source_hash':source_hash(),
              'input_sha256':digest(fleet.as_dict()),'fixtures_sha256':digest(fixtures) if fixtures is not None else None,
              'records_sha256':digest(records),'score_sha256':digest(score_value),'parameters':execution,
              'budget':budget,'transform':transform,'evaluation':evaluation,'generation':fleet.generation,
              'decision_cycle':fleet.decision_cycle,'policy_cost_ratio':fleet.policy_cost_ratio,
              'evaluation_cost_ratio':fleet.cost_ratio,'cost_assumption':records[0]['cost_assumption'],
              'reconstruction':'exact' if adapter!='live' else 'saved_narratives_exact'}
    manifest['run_id']=digest(manifest)
    root.parent.mkdir(parents=True,exist_ok=True)
    staging=Path(tempfile.mkdtemp(prefix='.'+root.name+'-',dir=root.parent))
    try:
        write_json(staging/'input_snapshot.json',fleet.as_dict())
        if fixtures is not None:write_json(staging/'fixture_snapshot.json',fixtures)
        with open(staging/'audit.jsonl','w',encoding='utf-8') as fh:
            for record in records:fh.write(canonical_json(dict(record,run_id=manifest['run_id']))+'\n')
        _rows_to_csv(records,staging/'decisions.csv',DECISION_COLUMNS)
        write_json(staging/'score.json',score_value)
        manifest['files']={p.name:file_hash(p) for p in sorted(staging.iterdir())}
        manifest['manifest_sha256']=digest(manifest)
        write_json(staging/'run_manifest.json',manifest)
        if root.exists():root.rmdir() # succeeds only for an empty target
        staging.rename(root)
    finally:
        if staging.exists():shutil.rmtree(staging)
    return manifest


def _check_adapter_snapshot(execution,fixtures,records,reconstruction):
    adapter=execution['adapter']
    if (adapter=='replay')!=(fixtures is not None):
        fail('fixtures','required for replay and prohibited otherwise')
    if reconstruction!=('saved_narratives_exact' if adapter=='live' else 'exact'):
        fail('manifest.reconstruction','does not match adapter')
    if adapter!='replay':return
    if not isinstance(fixtures,dict):fail('fixtures','expected object')
    for record in records:
        count=record['requested_samples']
        if not count:continue  # direct evidence baselines consume no narratives
        pack=evidence_from_dict(record['trace']['evidence'])
        selected=fixtures.get(record['asset_id'])
        if not isinstance(selected,list) or len(selected)<count:
            fail('fixtures','missing requested replay samples for '+record['asset_id'])
        decoded=[_decode(row,pack,'replay').as_dict() for row in selected[:count]]
        if canonical_json(decoded)!=canonical_json(record['trace']['narratives']):
            fail('fixtures','selected samples differ from saved narratives')


def _verify_run(out,reexecute=True):
    from .cli import _read_fleet
    root=Path(out);manifest=load_json(root/'run_manifest.json')
    if manifest.get('schema_version')!='1.9':
        fail('manifest','expected run schema 1.9; use the recorded release for older snapshots')
    expected=manifest.get('manifest_sha256');body={k:v for k,v in manifest.items() if k!='manifest_sha256'}
    if expected!=digest(body):fail('manifest','checksum mismatch')
    if manifest.get('software_version')!=__version__:
        fail('manifest.software_version','differs from this installation; use the recorded release or regenerate from inputs')
    if manifest.get('source_hash')!=source_hash():
        fail('manifest.source_hash','differs from installed core sources; use the recorded source or regenerate from inputs')
    header={k:v for k,v in manifest.items() if k not in ('manifest_sha256','files','run_id')}
    if manifest['run_id']!=digest(header):fail('manifest.run_id','checksum mismatch')
    required={'input_snapshot.json','audit.jsonl','decisions.csv','score.json'}
    if manifest['fixtures_sha256'] is not None:required.add('fixture_snapshot.json')
    if set(manifest['files'])!=required:fail('manifest.files','unexpected file set')
    if {p.name for p in root.iterdir()}!=required|{'run_manifest.json'}:fail('run','unexpected or missing file')
    for name,sha in manifest['files'].items():
        if file_hash(root/name)!=sha:fail(name,'checksum mismatch')
    fleet=_read_fleet(root/'input_snapshot.json')
    if digest(fleet.as_dict())!=manifest['input_sha256']:fail('input','content mismatch')
    fixtures=load_json(root/'fixture_snapshot.json') if manifest['fixtures_sha256'] is not None else None
    if fixtures is not None and digest(fixtures)!=manifest['fixtures_sha256']:fail('fixtures','content mismatch')
    records=load_jsonl(root/'audit.jsonl')
    for r in records:
        if r.pop('run_id')!=manifest['run_id']:fail('audit','run identity mismatch')
    validate_records(records,fleet)
    if canonical_json(records[0]['trace']['inference_context'])!=canonical_json(inference_context(fleet)):
        fail('records.inference_context','does not match input snapshot')
    if digest(records)!=manifest['records_sha256']:fail('audit','content mismatch')
    budget,transform=_transform_settings(records)
    if canonical_json(manifest['parameters'])!=canonical_json(records[0]['trace']['execution']):
        fail('parameters','differ from record execution')
    if canonical_json((manifest['budget'],manifest['transform']))!=canonical_json((budget,transform)):
        fail('manifest','transform settings differ from records')
    expected_header={'generation':fleet.generation,'decision_cycle':fleet.decision_cycle,
                     'policy_cost_ratio':fleet.policy_cost_ratio,'evaluation_cost_ratio':fleet.cost_ratio,
                     'cost_assumption':records[0]['cost_assumption']}
    if any(canonical_json(manifest[k])!=canonical_json(v) for k,v in expected_header.items()):
        fail('manifest','input metadata differs')
    if any(r['policy_cost_ratio']!=fleet.policy_cost_ratio for r in records):
        fail('records','saved inference policy differs from input snapshot')
    _check_adapter_snapshot(manifest['parameters'],fixtures,records,manifest['reconstruction'])
    _verify_decision_csv(root/'decisions.csv',records)
    score=load_json(root/'score.json')
    if digest(score)!=manifest['score_sha256']:fail('score','content mismatch')
    from .metrics import normalized_score
    if manifest['evaluation'] is not None and normalized_score(score_run(records,fleet,**manifest['evaluation']).as_dict())!=normalized_score(score):
        fail('score','cannot reproduce from recorded evaluation assumptions')
    expected_pipeline=budget_policy(budget) if budget else manifest['parameters']['pipeline']
    if manifest['evaluation'] is not None and manifest['evaluation']['pipeline']!=expected_pipeline:
        fail('score.pipeline','does not match recorded policy')
    if manifest['evaluation'] is None and score!={'status':'unavailable','reason':'effectiveness score not supplied'}:
        fail('score','unavailable score requires the declared sentinel')
    status='not_requested'
    if reexecute:
        if manifest['parameters']['adapter']=='live':status='saved_narratives_exact'
        else:
            if _reconstruct(fleet,manifest['parameters'],fixtures,budget,transform)!=records:
                fail('audit','cannot reconstruct decisions')
            status='exact'
    return {'valid':True,'run_id':manifest['run_id'],'n_records':len(records),'reconstruction':status,
            'checks':{'file_integrity':'passed','record_semantics':'exact_from_saved_narratives',
                      'software_identity':'version_and_core_sources_match',
                      'inference_context':'bound_to_input',
                      'adapter_snapshot':'passed','csv_consistency':'passed','score_consistency':'passed' if manifest['evaluation'] is not None else 'not_available',
                      'generation_reconstruction':'not_reexecuted' if manifest['parameters']['adapter']=='live' else status},
            'assurance':'content consistency, not authentication or deployment approval'}


def verify_run(out,reexecute=True):
    if type(reexecute) is not bool:fail('reexecute','must be boolean')
    try:return _verify_run(out,reexecute)
    except (KeyError,TypeError,AttributeError,IndexError) as exc:
        fail('run','malformed run snapshot: '+str(exc))
