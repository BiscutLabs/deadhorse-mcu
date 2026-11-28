"""Four-state cold/stopped-clock reset check of the actual emitted pipeline."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[3]
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main(a):
    out=(ROOT/a.output).resolve();out.relative_to(ROOT/'build');out.mkdir(parents=True,exist_ok=False)
    proof=(ROOT/a.proof).resolve();proof.relative_to(ROOT/'build')
    evidence=json.loads((proof/'result.json').read_text())
    if evidence['status']!='pass':raise ValueError('Missing local-depth proof')
    for p,h in evidence['source_sha256'].items():
        if sha(ROOT/p)!=h:raise ValueError('Changed formal source '+p)
    source=ROOT/'hw/lib/formal/reset_distribution_start.c'
    paths=[Path(__file__),source,proof/'result.json',ROOT/'tools/env/lock.json']
    receipt=dict(status='running',command=sys.argv,input_sha256={str(p):sha(p) for p in paths},runs=[],
        scope='Four-state event simulation, actual emitted ResetDistribution ports only; cold assertion before any clock and stopped-high reassertion, exact release depth; no physical timing or analog claim.')
    receipt['tools']={n:dict(path=str(Path(shutil.which(n)).resolve()),sha256=sha(Path(shutil.which(n)).resolve()))
                      for n in ('iverilog','iverilog-vpi','vvp')}
    started=time.monotonic()
    def run(argv,label,cwd=ROOT,env=None):
        begin=time.monotonic();r=subprocess.run(argv,cwd=cwd,env=env,capture_output=True,text=True,timeout=120)
        (out/(label+'.log')).write_text(r.stdout+r.stderr)
        receipt['runs'].append(dict(command=argv,returncode=r.returncode,seconds=time.monotonic()-begin,log=label+'.log'))
        if r.returncode:raise ValueError(label+' failed')
        return r.stdout+r.stderr
    try:
        run(['iverilog-vpi','--name=reset_start',str(source)],'vpi',cwd=out)
        for variant,top in [('correct','ResetDistribution'),('corrupt','ResetDistribution_2')]:
            hdl=proof/'emit'/variant/(top+'.sv');receipt['input_sha256'][str(hdl)]=sha(hdl)
            proof_input=proof/variant/'src'/(top+'.sv')
            if sha(hdl)!=sha(proof_input):raise ValueError('HDL differs from actual solver input')
            receipt['input_sha256'][str(proof_input)]=sha(proof_input)
            run(['iverilog','-g2012','-s',top,'-o',str(out/(variant+'.vvp')),str(hdl)],variant+'-compile')
            log=run(['vvp','-M'+str(out),'-mreset_start',str(out/(variant+'.vvp'))],variant,
                    env=dict(os.environ,T44_RESET_TOP=top))
            if variant=='correct':
                if 'PASS RESET_START cold-no-clock' not in log or 'FAIL' in log:raise ValueError('Cold reset check failed')
            elif 'FAIL RESET_START step=6 expected=1 aval=0 bval=0' not in log or 'PASS' in log:
                raise ValueError('Late release fault not detected on the expected edge')
        if any(sha(p)!=h for p,h in receipt['input_sha256'].items()):raise ValueError('Inputs changed during simulation')
        receipt['status']='pass'
    except Exception as exc:receipt.update(status='failed',error=str(exc))
    receipt['seconds']=time.monotonic()-started
    receipt['artifact_sha256']={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()}
    (out/'result.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(receipt['status'].upper(),receipt.get('error',''),flush=True)
    return receipt['status']=='pass'


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--proof',required=True);p.add_argument('--output',required=True)
    sys.exit(0 if main(p.parse_args()) else 1)
