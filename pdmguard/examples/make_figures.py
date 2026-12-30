"""Optional grayscale figures with input hashes and transactional publication."""
import csv
import json
import math
import sys
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
source_root=Path(__file__).resolve().parents[1]
if (source_root/'pdmguard/__init__.py').is_file():sys.path.insert(0,str(source_root))
from pdmguard import __version__
from pdmguard.outputs import atomic_directory
from pdmguard.run_io import file_hash
from pdmguard.validation import digest,fail,load_json,number,integer


def _check_parent(root, inputs):
    """Check the parent's checksum and the three plotted inputs, not all runs."""
    path=root/'benchmark_manifest.json'
    if not path.is_file():return None,'absent'
    manifest=load_json(path)
    if not isinstance(manifest,dict):fail('benchmark_manifest','expected object')
    if manifest.get('schema_version') not in ('1.3','1.4','1.5','1.6','1.8','1.9') or manifest.get('status')!='complete':
        fail('benchmark_manifest','expected a completed supported benchmark')
    body={k:v for k,v in manifest.items() if k!='manifest_sha256'}
    if manifest.get('manifest_sha256')!=digest(body):fail('benchmark_manifest','checksum mismatch')
    if not isinstance(manifest.get('files'),dict):fail('benchmark_manifest.files','expected object')
    for name, sha in inputs.items():
        if manifest['files'].get(name)!=sha:
            fail('benchmark_manifest.files.'+name,'does not match plotted input')
    if manifest.get('configuration_sha256')!=digest(load_json(root/'config.json')):
        fail('benchmark_manifest.configuration_sha256','does not match configuration')
    return file_hash(path),'manifest_checksum_and_plot_inputs'


def _sweep_spec(configuration):
    spec=configuration.get('coverage_sweep')
    if spec is None:
        seeds=configuration.get('fleet_seeds')
        if not isinstance(seeds,list) or not seeds:fail('config.fleet_seeds','required for legacy sweep identity')
        spec={'pipeline':'P4','fleet_seed':seeds[0],'biases':['none','B3'],
              'abstain_below':[i*.05 for i in range(21)]}
    if not isinstance(spec,dict) or set(spec)!={'pipeline','fleet_seed','biases','abstain_below'}:
        fail('config.coverage_sweep','expected pipeline, fleet_seed, biases and abstain_below')
    if spec['pipeline'] not in ('P4','P4V2') or spec['biases']!=['none','B3']:
        fail('config.coverage_sweep','this figure compares P4 or P4V2 in none and B3')
    integer(spec['fleet_seed'],'config.coverage_sweep.fleet_seed')
    grid=spec['abstain_below']
    if not isinstance(grid,list) or len(grid)<2:fail('config.coverage_sweep','expected at least two thresholds')
    for value in grid:number(value,'config.coverage_sweep.abstain_below',0,1)
    grid=sorted(grid)
    if any(math.isclose(a,b,rel_tol=0,abs_tol=1e-12) for a,b in zip(grid,grid[1:])):
        fail('config.coverage_sweep','duplicate or indistinguishable thresholds')
    return dict(spec,abstain_below=grid)


def _ordered_sweep(rows,fields,configuration,required):
    identity={'fleet_seed','pipeline','abstain_below','n_assets'}
    if not identity<=set(fields):
        if required or identity&set(fields):fail('coverage_risk.csv','complete sweep identity columns are required')
        return rows  # private renderer also accepts minimal coordinate fixtures
    spec=_sweep_spec(configuration);grid=spec['abstain_below'];indexed={}
    for i,row in enumerate(rows,2):
        loc=f'coverage_risk.csv:{i}'
        seed=int(row['fleet_seed']);assets=int(row['n_assets'])
        integer(seed,loc+'.fleet_seed');integer(assets,loc+'.n_assets',1)
        if seed!=spec['fleet_seed'] or row['pipeline']!=spec['pipeline'] or assets!=configuration['n_assets']:
            fail(loc,'fleet seed, policy or asset count differs from plotted experiment')
        if row['bias'] not in spec['biases']:fail(loc,'unexpected plotted condition')
        cutoff=number(float(row['abstain_below']),loc+'.abstain_below',0,1)
        matches=[j for j,t in enumerate(grid) if math.isclose(cutoff,t,rel_tol=0,abs_tol=1e-12)]
        if len(matches)!=1:fail(loc,'threshold is not uniquely in declared sweep')
        key=(row['bias'],matches[0])
        if key in indexed:fail(loc,'duplicate condition and threshold')
        indexed[key]=row
    expected={(bias,j) for bias in spec['biases'] for j in range(len(grid))}
    if set(indexed)!=expected:fail('coverage_risk.csv','incomplete declared sweep')
    return [indexed[bias,j] for bias in spec['biases'] for j in range(len(grid))]


def _validate_inputs(root,require_sweep_identity=True):
    configuration=load_json(root/'config.json')
    if not isinstance(configuration,dict):fail('config','expected object')
    integer(configuration.get('n_assets'),'config.n_assets',1)
    summary=load_json(root/'summary.json')
    if not isinstance(summary,list) or not summary:fail('summary','expected nonempty list')
    index={}
    for i,row in enumerate(summary):
        loc=f'summary[{i}]'
        if not isinstance(row,dict) or not all(k in row for k in ('bias','pipeline','cost_mean','cost_ci_low','cost_ci_high')):
            fail(loc,'missing grouping or cost fields')
        if not all(isinstance(row[k],str) and row[k] for k in ('bias','pipeline')):
            fail(loc,'invalid grouping values')
        key=(row['bias'],row['pipeline'])
        if key in index:fail(loc,'duplicate bias and pipeline group')
        index[key]=row
        number(row['cost_mean'],loc+'.cost_mean',low=0)
        lo,hi=row['cost_ci_low'],row['cost_ci_high']
        if (lo is None)!=(hi is None):fail(loc,'interval endpoints must both be present or null')
        if lo is not None:
            number(lo,loc+'.cost_ci_low',low=0);number(hi,loc+'.cost_ci_high',low=lo)
    for bias in ('none','B1','B2','B3','B4','B5'):
        for pipeline in configuration.get('plot_policies',('P2','P3','P4','P5','P6','HUMAN')):
            if (bias,pipeline) not in index:fail('summary','missing plotted group '+bias+'/'+pipeline)
    try:
        with (root/'coverage_risk.csv').open(newline='',encoding='utf-8') as fh:
            reader=csv.DictReader(fh,strict=True);fields=reader.fieldnames
            if not fields or len(fields)!=len(set(fields)) or not {'bias','coverage','selective_error','cost'}<=set(fields):
                fail('coverage_risk.csv','missing or duplicate headers')
            rows=list(reader)
        if not rows:fail('coverage_risk.csv','expected nonempty rows')
        for i,row in enumerate(rows,2):
            loc=f'coverage_risk.csv:{i}'
            if None in row or any(v is None for v in row.values()):fail(loc,'row width differs from header')
            coverage=number(float(row['coverage']),loc+'.coverage',0,1)
            number(float(row['cost']),loc+'.cost',low=0)
            if row['selective_error']=='':
                if coverage!=0:fail(loc,'undefined error requires zero coverage')
            else:
                number(float(row['selective_error']),loc+'.selective_error',0,1)
                if coverage==0:fail(loc,'zero coverage requires undefined error')
        if not {'none','B3'}<={r['bias'] for r in rows}:fail('coverage_risk.csv','missing plotted condition')
        rows=_ordered_sweep(rows,fields,configuration,require_sweep_identity)
    except (csv.Error,UnicodeError,ValueError) as exc:
        fail('coverage_risk.csv','invalid table: '+str(exc))
    return configuration,index,rows


def _draw(root,out):
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'axes.spines.top':False,
                         'axes.spines.right':False,'svg.fonttype':'none','svg.hashsalt':'pdmguard-1.10.0','savefig.bbox':'tight'})
    configuration,index,rows=_validate_inputs(root,require_sweep_identity=False)
    conditions=['none','B1','B2','B3','B4','B5'];pipelines=configuration.get('plot_policies',['P2','P3','P4','P5','P6','HUMAN'])
    fig,ax=plt.subplots(figsize=(7.4,3.8))
    x=np.arange(6);width=.13
    colors=['.92','.74','.50','.99','.29','.12'];hatches=['//','..','xx','\\\\','','--']
    for j,p in enumerate(pipelines):
     vals=[index[b,p]['cost_mean'] for b in conditions]
     lows=[index[b,p]['cost_ci_low'] for b in conditions];highs=[index[b,p]['cost_ci_high'] for b in conditions]
     positions=x+(j-2.5)*width
     ax.bar(positions,vals,width,label=p,color=colors[j],edgecolor='black',linewidth=.6,hatch=hatches[j])
     valid=[i for i,lo in enumerate(lows) if lo is not None]
     if valid:
      centers=[(lows[i]+highs[i])/2 for i in valid]
      distances=[[centers[k]-lows[i] for k,i in enumerate(valid)],
                 [highs[i]-centers[k] for k,i in enumerate(valid)]]
      ax.errorbar(positions[valid],centers,yerr=distances,fmt='none',ecolor='black',elinewidth=.7,capsize=1.5)
    ax.set_xticks(x,['Reference','B1','B2','B3','B4','B5']);ax.set_ylabel('Mean cost per '+str(configuration['n_assets'])+' assets')
    ax.set_ylim(bottom=0);ax.grid(axis='y',color='.87',linewidth=.5);ax.set_axisbelow(True)
    ax.legend(ncol=6,loc='upper center',bbox_to_anchor=(.5,1.17),frameon=False,fontsize=8)
    fig.tight_layout()
    for suffix in ('png','svg'):fig.savefig(out/('figure1_cost.'+suffix),dpi=300,metadata={'Date':None} if suffix=='svg' else None)
    plt.close(fig)
    fig,axs=plt.subplots(1,2,figsize=(7.4,3.4))
    for bias,style in [('none','o-'),('B3','s--')]:
     all_rs=[r for r in rows if r['bias']==bias]
     rs=[r for r in all_rs if r['selective_error']!='']
     cov=[float(r['coverage']) for r in rs]
     axs[0].plot(cov,[float(r['selective_error']) for r in rs],style,color='black' if bias=='none' else '.5',markersize=3,label='Reference' if bias=='none' else 'B3 drift')
     axs[1].plot([float(r['coverage']) for r in all_rs],[float(r['cost']) for r in all_rs],style,color='black' if bias=='none' else '.5',markersize=3)
    for ax in axs:
     ax.set_xlabel('Autonomous coverage');ax.set_xlim(0,1);ax.grid(color='.88',linewidth=.5)
    axs[0].set_ylabel('Conditional autonomous error');axs[0].set_ylim(0,1);axs[0].legend(frameon=False,fontsize=8)
    axs[1].set_ylabel('Total modeled cost');axs[1].set_ylim(bottom=0)
    fig.tight_layout()
    for suffix in ('png','svg'):fig.savefig(out/('figure2_coverage.'+suffix),dpi=300,metadata={'Date':None} if suffix=='svg' else None)
    plt.close(fig)


def make_figures(root,out=None):
    root=Path(root)
    destination=Path(out) if out is not None else root/'figures'
    with atomic_directory(destination) as staging:
        inputs={name:file_hash(root/name) for name in ('summary.json','coverage_risk.csv','config.json')}
        benchmark=root/'benchmark_manifest.json'
        parent_hash,parent_check=_check_parent(root,inputs)
        _validate_inputs(root)
        try:
            _draw(root,staging)
        finally:
            plt.close('all')
        if inputs!={name:file_hash(root/name) for name in inputs}:
            fail('figures','input files changed while plotting')
        if parent_hash!=(file_hash(benchmark) if benchmark.is_file() else None):
            fail('figures','benchmark manifest changed while plotting')
        manifest={'schema_version':'1.9','software_version':__version__,'status':'complete',
                  'input_files':inputs,'benchmark_manifest_sha256':parent_hash,
                  'parent_verification':parent_check,'table_semantics':'passed','coverage_axis_limits':[0,1],
                  'sweep_identity':_sweep_spec(load_json(root/'config.json')),
                  'curve_order':'ascending declared abstain_below within condition',
                  'interval_rendering':'each available interval at its supplied endpoints',
                  'files':{p.name:file_hash(p) for p in sorted(staging.iterdir()) if p.is_file()}}
        manifest['manifest_sha256']=digest(manifest)
        (staging/'figure_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return destination


def main():
    root=Path(sys.argv[1] if len(sys.argv)>1 else 'paper_results')
    out=Path(sys.argv[2]) if len(sys.argv)>2 else None
    print('Created figures and input manifest in '+str(make_figures(root,out)))


if __name__=='__main__':main()
