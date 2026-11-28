"""T44 authenticated mapping derivative: replicate proved release stages only."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'hw/top/reference/measurements/t32'))
from t32_layered_reset import layered
from tools.timing.fanout import buffer_module,verify as verify_buffers
from tools.physical.reset_distribution_binding import bind
from tools.physical.reset_replication import replicate,verify

YOSYS_SHA256='7c3e3396b38c129dd7485be5a0a0f0da8e495a94c8fd486059e3bea043a588d6'

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def finish(module,macro_widths):
    primary={b for p in module['ports'].values() if p['direction']=='input' for b in p['bits']}
    resets={b for c in module['cells'].values() for p,bs in c['connections'].items()
            if p in ('RN','SETN') for b in bs if isinstance(b,int)}-primary
    result,reset_buffers,reset_rows=layered(module,resets)
    sources={b for c in result['cells'].values() if c['type'] in macro_widths
             for p,d in c['port_directions'].items() if d=='input' and p!='CLK'
             for b in c['connections'][p] if isinstance(b,int)}
    before=result
    result,sram_buffers=buffer_module(before,'oscIn',limit=4,source_bits=sources,prefix='sram_load_')
    verify_buffers(before,result,sram_buffers)
    aliases={};prefix='digital.subsystem.usb.'
    for name in list(result['cells']):
        if name.startswith(prefix+'usb_enable_replica_'):
            short=name.removeprefix(prefix)
            if short in result['cells']:raise ValueError('USB replica name collision')
            cell=result['cells'].pop(name);aliases[name]=short
            cell['attributes']['usb_enable_original']=prefix+cell['attributes']['usb_enable_original']
            result['cells'][short]=cell
    return result,reset_buffers,reset_rows,sram_buffers,aliases


def validate_distribution(directory):
    """Recheck the derivative graph; inherited island evidence is conditional."""
    directory=Path(directory).resolve()
    r=json.loads((directory/'result.json').read_text());d=r['reset_distribution']
    if r['status']!='mapped' or sha(directory/'canonical.json')!=r['mapped_sha256']:
        raise ValueError('Changed reset-distribution map')
    for p,h in d['input_sha256'].items():
        if sha(p)!=h:raise ValueError('Changed reset-distribution dependency '+p)
    for p,h in d['artifact_sha256'].items():
        if sha(directory/p)!=h:raise ValueError('Changed reset-distribution artifact '+p)
    parent=Path(d['parent_directory'])
    source=json.loads((parent/'unbuffered.json').read_text())['modules']['DeadhorseSoc']
    changed=json.loads((directory/'replicated.json').read_text())
    binding=json.loads((directory/'distribution-binding.json').read_text())
    witness=json.loads((directory/'replication.json').read_text())
    verify(source,changed,binding['cells'],witness['copies'],d['bound'])
    lock=json.loads((ROOT/'hw/vendor/gf180_sram/gf180_sram.lock.json').read_text())
    rebuilt=finish(changed,{lock['macro'],lock['retained_macro']})[0]
    if rebuilt!=json.loads((directory/'mapped.json').read_text())['modules']['DeadhorseSoc']:
        raise ValueError('Reset derivative buffering differs from verified graph')
    return dict(status='pass',method='Exact physical-copy collapse followed by original buffering recipe',
                parent_directory=str(parent),copies=witness['copy_count'])

def main(a):
    start=time.monotonic();base=(ROOT/a.map).resolve();base.relative_to(ROOT/'build')
    out=(ROOT/a.output).resolve();out.relative_to(ROOT/'build');out.mkdir(parents=True,exist_ok=False)
    receipt=json.loads((base/'result.json').read_text())
    if receipt['status']!='mapped' or sha(base/'canonical.json')!=receipt['mapped_sha256']:
        raise ValueError('Unauthenticated parent mapping')
    checkpoints=receipt.get('checkpoint_sha256',{})
    for name in ('hier.json','flat.json','unbuffered.json','mapped.json','analog-sockets.json',
                 'island-preservation.json','sram-instances.json'):
        if checkpoints.get(name)!=sha(base/name):
            raise ValueError('Missing or changed producer-bound mapping checkpoint '+name)
    inputs={str(base/'result.json'):sha(base/'result.json')}
    inputs.update({str(base/name):h for name,h in checkpoints.items()})
    executable=Path(shutil.which('yosys') or '/missing-yosys').resolve()
    lock=ROOT/'tools/env/lock.json'
    if Path('/opt/deadhorse-env/lock.json').read_bytes()!=lock.read_bytes() or sha(executable)!=YOSYS_SHA256:
        raise ValueError('Use authenticated pinned repository environment/Yosys')
    inputs[str(executable)]=sha(executable);inputs[str(lock)]=sha(lock)
    # Freeze the complete evidence directories and the cold-start check's
    # external dependencies before binding. Never bless a changed receipt.
    evidence_dirs=[(ROOT/a.proof).resolve().parent,(ROOT/a.cold_start).resolve().parent]
    def evidence_files():return {str(p) for d in evidence_dirs for p in d.rglob('*') if p.is_file()}
    evidence_names=evidence_files()
    for name in evidence_names:inputs[name]=sha(name)
    proof_receipt=json.loads((ROOT/a.proof).read_text())
    for name,h in proof_receipt['source_sha256'].items():
        file=ROOT/name
        if sha(file)!=h:raise ValueError('Changed distribution proof dependency '+name)
        inputs[str(file)]=h
    cold_start=json.loads((ROOT/a.cold_start).read_text())
    for name,h in cold_start['input_sha256'].items():
        file=Path(name) if Path(name).is_absolute() else ROOT/name
        if sha(file)!=h:raise ValueError('Changed cold-start dependency '+name)
        inputs[str(file)]=h
    for field in ('input_sha256','emitted_sha256'):
        for p,h in receipt[field].items():
            file=ROOT/p.removeprefix('/work/')
            if sha(file)!=h:raise ValueError('Stale parent mapping input '+p)
            inputs[str(file)]=h
    for name in ('canonical.json','mapped.json','unbuffered.json','flat.json','hier.json','analog-sockets.json'):
        inputs[str(base/name)]=sha(base/name)
    for file in [Path(__file__),Path(__file__).with_name('reset_replication.py'),Path(__file__).with_name('reset_distribution_binding.py')]:
        inputs[str(file)]=sha(file)
    def run(lines,label):
        script=out/(label+'.ys');script.write_text('\n'.join(lines)+'\n')
        with (out/(label+'.log')).open('w') as log:
            subprocess.run([str(executable),'-Q','-T','-s',str(script)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=120)
    # Reproduce the sealed canonical graph from its intermediate checkpoint.
    # This prevents an independently edited intermediate being blessed by name.
    run([f'read_json {base}/mapped.json',f'write_json {out}/parent-canonical.json'],'parent-replay')
    if sha(out/'parent-canonical.json')!=receipt['mapped_sha256']:
        raise ValueError('Intermediate mapping does not reproduce sealed canonical graph')
    design=json.loads((base/'unbuffered.json').read_text());module=design['modules']['DeadhorseSoc']
    sram_lock=json.loads((ROOT/'hw/vendor/gf180_sram/gf180_sram.lock.json').read_text())
    macros={sram_lock['macro'],sram_lock['retained_macro']}
    previous=finish(module,macros)[0]
    if previous!=json.loads((base/'mapped.json').read_text())['modules']['DeadhorseSoc']:
        raise ValueError('Original buffering recipe does not recover the sealed map')
    binding=bind(json.loads((base/'hier.json').read_text()),json.loads((base/'flat.json').read_text())['modules']['DeadhorseSoc'],
                 module,ROOT/a.proof,ROOT/a.cold_start)
    (out/'distribution-binding.json').write_text(json.dumps(binding,indent=2)+'\n')
    changed,copies=replicate(module,binding['cells'],a.limit)
    invariant=verify(module,changed,binding['cells'],copies,a.limit)
    (out/'replicated.json').write_text(json.dumps(changed))
    (out/'replication.json').write_text(json.dumps(dict(invariant,copy_count=len(copies),copies=copies,
        consumers='Every original input-pin consumer of the selected released state, including reset-qualified data controls, is preserved by equal-state substitution. No external or inout loads are permitted.'),indent=2)+'\n')
    mapped,reset_buffers,rows,sram_buffers,aliases=finish(changed,macros)
    design['modules']['DeadhorseSoc']=mapped
    (out/'mapped.json').write_text(json.dumps(design))
    cfg=json.loads((ROOT/'phys/gf180-ws-1x1/block-timing.json').read_text());lib=ROOT/cfg['liberty']
    run([f'read_json {out}/mapped.json','check -assert','scc -expect 0',f'tee -o {out}/area.txt stat -liberty {lib}',
         f'write_json {out}/canonical.json',f'write_verilog -noattr -noexpr {out}/mapped.v'],'export')
    (out/'analog-sockets.json').write_bytes((base/'analog-sockets.json').read_bytes())
    for name in ('island-preservation.json','sram-instances.json'):
        inputs[str(base/name)]=sha(base/name)
        (out/name).write_bytes((base/name).read_bytes())
    if evidence_files()!=evidence_names or any(sha(p)!=h for p,h in inputs.items()):
        raise ValueError('Mapping or proof dependencies changed')
    result=copy.deepcopy(receipt)
    parent_checkpoints=result.pop('checkpoint_sha256')
    result['checkpoint_sha256']={name:sha(out/name) for name in ('mapped.json','analog-sockets.json')}
    result.update(mapped_sha256=sha(out/'canonical.json'),verilog_sha256=sha(out/'mapped.v'),
        reset_buffers=len(reset_buffers),reset_roots=rows,replica_renames=aliases,
        reset_distribution=dict(parent_directory=str(base),parent_receipt_sha256=sha(base/'result.json'),input_sha256=inputs,
            parent_checkpoint_sha256=parent_checkpoints,
            tool=dict(executable=str(executable),sha256=sha(executable),environment_lock_sha256=sha(lock)),
            binding_sha256=sha(out/'distribution-binding.json'),replication_sha256=sha(out/'replication.json'),
            bound=a.limit,extra_flops=len(copies),seconds=time.monotonic()-start,
            scope='Equal-state physical copies of source-proved release pipeline stages; no new logical latency, cohort, data behavior, timing exception or hold repair. Physical qualification pending.'),
        projection='Exact graph collapse to original stage state, then original buffer verification; no protected core/FPU state change')
    result['sram_load_buffers']['count']=len(sram_buffers)
    result['reset_distribution']['artifact_sha256']={p.name:sha(p) for p in out.iterdir() if p.is_file()}
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    validate_distribution(out)
    print('MAPPED RESET DISTRIBUTION',len(copies),'extra state copies; physical timing unqualified',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('map','proof','cold-start','output'):p.add_argument('--'+n,required=True)
    p.add_argument('--limit',type=int,default=32)
    main(p.parse_args())
