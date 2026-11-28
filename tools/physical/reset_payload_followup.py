"""Authenticate current payload models and try one unchanged-property portfolio.

Retains the original PDR timeout and uses its exact miter inputs. A new complete
production emission binds those selected module graphs to current source.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.formal import validate_job


def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def source_snapshot():
    names=subprocess.check_output(['git','ls-files','-co','--exclude-standard'],cwd=ROOT,text=True).splitlines()
    return {n:sha(ROOT/n) for n in sorted(set(names))
            if (ROOT/n).is_file() and Path(n).suffix in ('.scala','.sbt','.py','.yaml','.json','.sv','.v')}


def normalized(value,old,new,attributes=False):
    if isinstance(value,dict):
        return {k:(v.replace(str(old)+'/',str(new)+'/').replace(old.relative_to(ROOT).as_posix()+'/',new.relative_to(ROOT).as_posix()+'/')
                   if attributes and k=='src' and isinstance(v,str) else normalized(v,old,new,k=='attributes'))
                for k,v in value.items()}
    if isinstance(value,list):return [normalized(v,old,new) for v in value]
    return value


def main(a):
    out=(ROOT/a.output).resolve();out.relative_to(ROOT/'build');out.mkdir(parents=True,exist_ok=False)
    previous=(ROOT/a.previous).resolve();previous.relative_to(ROOT/'build')
    old=json.loads((previous/'result.json').read_text())
    if old['status']!='unresolved':raise ValueError('Expected original timeout receipt')
    for group in ('source_sha256','artifact_sha256'):
        for name,h in old[group].items():
            path=ROOT/name if group=='source_sha256' else previous/name
            if sha(path)!=h:raise ValueError('Changed previous evidence '+str(path))
    receipt=dict(status='running',command=sys.argv,source_sha256=source_snapshot(),
        previous_sha256=sha(previous/'result.json'),runs=[],cases={},
        assumptions=old['assumptions'],scope=old['scope']+' Sampled logical async2sync semantics; no between-edge timing claim.')
    receipt['tools']={n:dict(path=str(Path(shutil.which(n)).resolve()),sha256=sha(Path(shutil.which(n)).resolve()))
                      for n in ('yosys','sby','yosys-smtbmc','z3','yices-smt2','verilator')}
    (out/'runner.py').write_bytes(Path(__file__).read_bytes())
    started=time.monotonic()
    def run(argv,label,cap=150):
        begin=time.monotonic();log=out/(label+'.log');log.parent.mkdir(parents=True,exist_ok=True)
        with log.open('w') as f:
            try:code=subprocess.run(argv,cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,timeout=cap).returncode
            except subprocess.TimeoutExpired:code=124
        row=dict(command=argv,returncode=code,seconds=time.monotonic()-begin,log=log.relative_to(out).as_posix())
        receipt['runs'].append(row);return row
    try:
        fresh=out/'emit'
        row=run([sys.executable,'tools/sbt.py',f'hw/runMain deadhorse.top.EmitSoc {fresh.relative_to(ROOT).as_posix()} production 8'],'emit',600)
        if row['returncode']:raise ValueError('Fresh production emission failed')
        receipt['emitted_sha256']={p.relative_to(ROOT).as_posix():sha(p) for p in fresh.rglob('*') if p.is_file()}
        original=ROOT/old['command'][old['command'].index('--after')+1]
        sources=sorted(fresh.glob('*.sv'))
        for top in ('BridgeTarget','SpiHost','AonSpi','Uart'):
            case=out/top;case.mkdir()
            script=case/'prepare.ys'
            script.write_text('\n'.join([f'read_slang --top {top} -DSYNTHESIS '+' '.join(map(str,sources)),
                f'prep -top {top} -flatten','memory_map','opt_clean','check -assert',f'write_json {case}/fresh.json','']))
            if run(['yosys','-Q','-T','-s',str(script)],top+'/prepare')['returncode']:raise ValueError(top+' fresh preparation failed')
            prior=json.loads((previous/top/'after-raw.json').read_text())
            current=json.loads((case/'fresh.json').read_text())
            if normalized(prior,original,fresh)!=current:raise ValueError(top+' source-bound model changed')
            model=current['modules'][top]
            row=dict(current_model_binding='exact graph equality, source-directory prefix relocation only',
                sequential_bits=sum(len(c['connections']['Q']) for c in model['cells'].values() if 'dff' in c['type']),
                cells=len(model['cells']),memories=sum('mem' in c['type'] for c in model['cells'].values()))
            receipt['cases'][top]=row
            if top=='BridgeTarget':
                jobs={j.get('variant'):j for j in old['jobs'] if j.get('case')==top}
                for variant,kind in [('correct','proof'),('valid-reset-removed','negative')]:
                    j=jobs[variant]
                    validate_job(previous/top/variant,kind,j['returncode'],j['solver_status'])
                row['result']='rebound_original_proof_and_fault';continue
            # The original complete miter/property is unchanged. Only engines
            # differ; all inputs, masks, assertions and initial reset stay.
            job=(previous/top/'correct.sby').read_text()
            if job.count('abc pdr')!=1:raise ValueError('Unexpected original engine configuration')
            job=job.replace('abc pdr','smtbmc yices\nsmtbmc z3')
            (case/'portfolio.sby').write_text(job)
            result=run(['sby','-d',str(case/'portfolio'),str(case/'portfolio.sby')],top+'/portfolio')
            status_path=case/'portfolio/status';status=status_path.read_text().split()[0] if status_path.exists() else 'ERROR'
            row.update(solver_status=status,seconds=result['seconds'])
            if status=='TIMEOUT':row['result']='unresolved'
            else:
                validate_job(case/'portfolio','proof',result['returncode'],status);row['result']='proved'
            print(top,row['result'],flush=True)
        if source_snapshot()!=receipt['source_sha256']:raise ValueError('Sources changed during source-bound replay')
        receipt['status']='unresolved' if any(c['result']=='unresolved' for c in receipt['cases'].values()) else 'pass'
    except Exception as exc:receipt.update(status='failed',error=str(exc))
    receipt['seconds']=time.monotonic()-started
    receipt['artifact_sha256']={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()}
    (out/'result.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(receipt['status'].upper(),receipt.get('error',''),flush=True)
    return receipt['status']=='pass'


def simulation(a):
    """Authorized fallback: real two-copy emitted models, independent initial state."""
    out=(ROOT/a.output).resolve();out.relative_to(ROOT/'build');out.mkdir(parents=True,exist_ok=False)
    binding=(ROOT/a.simulate).resolve();binding.relative_to(ROOT/'build')
    prior=(ROOT/a.previous).resolve();prior.relative_to(ROOT/'build')
    bound=json.loads((binding/'result.json').read_text());original=json.loads((prior/'result.json').read_text())
    if bound['status']!='unresolved' or bound['previous_sha256']!=sha(prior/'result.json'):
        raise ValueError('Missing exact source-bound timeout chain')
    # Historical runner bytes are archived in the receipt. Its HDL source and
    # build inputs must still match; tools updated for stricter guards are
    # independently recorded in this new receipt and do not rerun a timeout.
    for name,h in bound['artifact_sha256'].items():
        if sha(binding/name)!=h:raise ValueError('Changed binding artifact '+name)
    for name,h in bound['source_sha256'].items():
        if Path(name).suffix in ('.scala','.sbt','.sv','.v','.yaml','.json') and sha(ROOT/name)!=h:
            raise ValueError('Changed emission source '+name)
    for name,h in original['artifact_sha256'].items():
        if sha(prior/name)!=h:raise ValueError('Changed original model '+name)
    olddir=ROOT/original['command'][original['command'].index('--after')+1]
    for top in ('BridgeTarget','SpiHost','AonSpi','Uart'):
        before=json.loads((prior/top/'after-raw.json').read_text())
        fresh=json.loads((binding/top/'fresh.json').read_text())
        if normalized(before,olddir,binding/'emit')!=fresh:raise ValueError('Exact src-only graph binding failed '+top)
    jobs={j.get('variant'):j for j in original['jobs'] if j.get('case')=='BridgeTarget'}
    for variant,kind in [('correct','proof'),('valid-reset-removed','negative')]:
        j=jobs[variant];validate_job(prior/'BridgeTarget'/variant,kind,j['returncode'],j['solver_status'])
    receipt=dict(status='running',command=sys.argv,binding_sha256=sha(binding/'result.json'),
        original_sha256=sha(prior/'result.json'),source_sha256=source_snapshot(),runs=[],
        qualification='Simulation fallback only; full production widths, all public outputs equal after reset, three random-initialization seeds; unbounded serial payload equivalence remains unresolved.',
        current_binding='Exact module graphs; only src attribute directory prefixes relocated; original bridge PASS and actual negative FAIL revalidated.')
    started=time.monotonic()
    def run(argv,label,cap=120):
        log=out/(label+'.log');log.parent.mkdir(parents=True,exist_ok=True);begin=time.monotonic()
        with log.open('w') as f:
            try:code=subprocess.run(argv,cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,timeout=cap).returncode
            except subprocess.TimeoutExpired:code=124
        row=dict(command=argv,returncode=code,seconds=time.monotonic()-begin,log=log.relative_to(out).as_posix())
        receipt['runs'].append(row)
        if code:raise ValueError(label+' failed')
        return log.read_text()
    try:
        for index,top in enumerate(('SpiHost','AonSpi','Uart')):
            if top not in a.cases:continue
            directory=out/top;directory.mkdir()
            script=directory/'simulation.ys'
            script.write_text('\n'.join([f'read_json {prior/top}/before.json',f'read_json {prior/top}/after.json',
                'miter -equiv -make_outputs -flatten before after ResetPayloadMiter',
                'hierarchy -check -top ResetPayloadMiter','check -assert',
                f'write_verilog -noattr {directory}/miter.v','']))
            run(['yosys','-Q','-T','-s',str(script)],top+'/prepare')
            run(['verilator','--cc','--exe','--build','-j','2','-Wno-fatal','--x-initial','unique','--x-assign','unique',
                 '--top-module','ResetPayloadMiter','--Mdir',str(directory/'obj'),
                 '-CFLAGS',f'-DT44_CASE={index}',str(directory/'miter.v'),str(ROOT/'tools/physical/reset_payload_sim.cpp')],top+'/compile',180)
            for seed in (1,17,65537):
                text=run([str(directory/'obj/VResetPayloadMiter'),str(seed)],top+f'/seed-{seed}')
                if f'PASS RESET_PAYLOAD seed={seed} ' not in text:raise ValueError('Missing simulation completion')
                print(top,text.strip(),flush=True)
        if source_snapshot()!=receipt['source_sha256']:raise ValueError('Sources changed during simulation')
        receipt['status']='pass_simulation_fallback'
    except Exception as exc:receipt.update(status='failed',error=str(exc))
    receipt['seconds']=time.monotonic()-started
    receipt['artifact_sha256']={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()}
    (out/'result.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(receipt['status'].upper(),receipt.get('error',''),flush=True)
    return receipt['status']=='pass_simulation_fallback'


def rebind(a):
    """Read-only exact module replay against an already sealed production map.

    No solver or simulation is rerun. This binds local block evidence only;
    the changed reset distributor and production integration remain separate.
    """
    from tools.physical.reset_distribute import validate_distribution
    out=(ROOT/a.output).resolve();out.relative_to(ROOT/'build');out.mkdir(parents=True,exist_ok=False)
    (out/'executed-runner.py').write_bytes(Path(__file__).read_bytes())
    current=(ROOT/a.rebind).resolve();prior=(ROOT/a.previous).resolve()
    bound=(ROOT/a.simulate).resolve();started=time.monotonic();inputs={}
    def freeze(path,expected=None):
        path=Path(path).resolve();h=sha(path)
        if expected is not None and h!=expected:raise ValueError('Changed binding input '+str(path))
        if str(path) in inputs and inputs[str(path)]!=h:raise ValueError('Input changed during binding')
        inputs[str(path)]=h
    def receipt(directory):
        freeze(directory/'result.json');r=json.loads((directory/'result.json').read_text())
        for name,h in r['artifact_sha256'].items():freeze(directory/name,h)
        return r
    freeze(__file__);freeze(ROOT/'tools/env/lock.json')
    def helpers():
        return {Path(module.__file__).resolve() for module in list(sys.modules.values())
                if getattr(module,'__file__',None) and module.__file__.endswith('.py')
                and Path(module.__file__).resolve().is_relative_to(ROOT)}
    helper_files=helpers()
    for file in helper_files:freeze(file)
    validate_distribution(current)
    freeze(current/'result.json');mapped=json.loads((current/'result.json').read_text())
    for name,h in mapped['reset_distribution']['input_sha256'].items():freeze(name,h)
    for name,h in mapped['reset_distribution']['artifact_sha256'].items():freeze(current/name,h)
    parent=Path(mapped['reset_distribution']['parent_directory'])
    freeze(parent/'result.json');producer=json.loads((parent/'result.json').read_text())
    for field in ('input_sha256','emitted_sha256'):
        for name,h in producer[field].items():freeze(ROOT/name.removeprefix('/work/'),h)
    fresh=parent.parent/'emit';original=receipt(prior);portfolio=receipt(bound)
    if original['status']!='unresolved' or portfolio['status']!='unresolved' or portfolio['previous_sha256']!=sha(prior/'result.json'):
        raise ValueError('Invalid historical proof/portfolio chain')
    olddir=ROOT/original['command'][original['command'].index('--after')+1]
    yosys=Path(shutil.which('yosys')).resolve();freeze(yosys,portfolio['tools']['yosys']['sha256'])
    sources=sorted(fresh.glob('*.sv'));cases={};runs=[]
    expected_sources={str((ROOT/name.removeprefix('/work/')).resolve()):h
                      for name,h in producer['emitted_sha256'].items()
                      if (ROOT/name.removeprefix('/work/')).resolve().parent==fresh
                      and Path(name).suffix=='.sv'}
    def check_sources(actual):
        if not expected_sources or {str(p.resolve()) for p in actual}!=set(expected_sources):
            raise ValueError('Fresh import inventory differs from authenticated production emission')
    check_sources(sources)
    for file in sources:freeze(file,expected_sources[str(file.resolve())])
    controls=[]
    for label,modified in [('extra-import',sources+[fresh/'unsealed-negative.sv']),('missing-import',sources[1:])]:
        try:check_sources(modified)
        except ValueError:controls.append(label)
        else:raise ValueError('Import inventory fault accepted '+label)
    for top in ('BridgeTarget','SpiHost','AonSpi','Uart'):
        case=out/top;case.mkdir();script=case/'prepare.ys'
        script.write_text('\n'.join([f'read_slang --top {top} -DSYNTHESIS '+' '.join(map(str,sources)),
            f'prep -top {top} -flatten','memory_map','opt_clean','check -assert',f'write_json {case}/fresh.json','']))
        command=[str(yosys),'-Q','-T','-s',str(script)];start=time.monotonic()
        with (case/'prepare.log').open('w') as log:
            r=subprocess.run(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=150)
        runs.append(dict(command=command,seconds=time.monotonic()-start,returncode=r.returncode))
        if r.returncode:raise ValueError('Fresh preparation failed '+top)
        oldmodel=json.loads((prior/top/'after-raw.json').read_text())
        model=json.loads((case/'fresh.json').read_text())
        if normalized(oldmodel,olddir,fresh)!=model:raise ValueError('Payload model changed '+top)
        # The portfolio graph independently authenticates the historical join.
        if normalized(oldmodel,olddir,bound/'emit')!=json.loads((bound/top/'fresh.json').read_text()):
            raise ValueError('Historical portfolio graph differs '+top)
        entries=[j for j in original['jobs'] if j.get('case')==top and j.get('variant') is not None]
        jobs={j['variant']:j for j in entries}
        if len(entries)!=2 or set(jobs)!={'correct','valid-reset-removed'}:
            raise ValueError('Missing/duplicate original property jobs '+top)
        j=jobs['valid-reset-removed'];validate_job(prior/top/'valid-reset-removed','negative',j['returncode'],j['solver_status'])
        if top=='BridgeTarget':
            j=jobs['correct'];validate_job(prior/top/'correct','proof',j['returncode'],j['solver_status'])
            cases[top]='exact local model; original unbounded proof and negative revalidated'
        else:
            j=jobs['correct']
            if j['solver_status']!='TIMEOUT' or (prior/top/'correct/status').read_text().split()[0]!='TIMEOUT':
                raise ValueError('Original local proof is not the stated timeout '+top)
            cases[top]='exact local model; original unbounded TIMEOUT retained; simulation receipts not revalidated by this mode'
    if helpers()!=helper_files:raise ValueError('Helper inventory changed during binding')
    check_sources(sorted(fresh.glob('*.sv')))
    if not all(sha(p)==h for p,h in inputs.items()):raise ValueError('Input changed during binding')
    result=dict(status='pass_exact_local_payload_binding',seconds=time.monotonic()-started,input_sha256=inputs,
        cases=cases,runs=runs,collector_controls=controls,
        artifact_sha256={str(p.relative_to(out)):sha(p) for p in out.rglob('*') if p.is_file()},
        scope='Exact emitted local-block models only, source-directory relocation in src attributes only. No solver rerun, timeout relabeling, production reset-distribution/integration equivalence, or simulation-receipt replay.')
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n');print(result['status'],result['seconds'],flush=True)
    return True


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--previous',required=True);p.add_argument('--output',required=True)
    p.add_argument('--simulate',help='Source-bound portfolio receipt for the authorized simulation fallback')
    p.add_argument('--rebind',help='Sealed distributed production map; exact local-model replay only, no solver or simulation')
    p.add_argument('--cases',nargs='+',choices=('SpiHost','AonSpi','Uart'),default=('SpiHost','AonSpi','Uart'))
    a=p.parse_args()
    if a.rebind and not a.simulate:p.error('--rebind requires the historical --simulate portfolio receipt')
    if a.rebind:
        output=(ROOT/a.output).resolve();output.relative_to(ROOT/'build')
        if output.exists():raise FileExistsError(output)
        started=time.monotonic()
        try:success=rebind(a)
        except Exception as exc:
            output.mkdir(parents=True,exist_ok=True)
            (output/'failure.json').write_text(json.dumps(dict(status='failed_local_binding',
                command=sys.argv,error_type=type(exc).__name__,error=str(exc),seconds=time.monotonic()-started,
                scope='No binding accepted; partial preparation artifacts/logs retained.'),indent=2)+'\n')
            raise
    else:success=simulation(a) if a.simulate else main(a)
    sys.exit(0 if success else 1)
