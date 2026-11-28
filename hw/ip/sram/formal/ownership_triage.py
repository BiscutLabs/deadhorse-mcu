"""One unchanged-property portfolio after measuring a sealed ownership timeout."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT))
from tools.formal import validate_job

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main(a):
    old=(ROOT/a.previous).resolve();old.relative_to(ROOT/'build')
    out=(ROOT/a.output).resolve();out.relative_to(ROOT/'build');out.mkdir(parents=True,exist_ok=False)
    receipt=json.loads((old/'result.json').read_text())
    if receipt['status']!='unresolved':raise ValueError('Expected unresolved original receipt')
    inputs={str(old/'result.json'):sha(old/'result.json'),str(Path(__file__)):sha(__file__)}
    for field,base in [('source_sha256',ROOT),('artifact_sha256',old)]:
        for name,h in receipt[field].items():
            p=base/name
            if sha(p)!=h:raise ValueError('Stale original evidence '+name)
            inputs[str(p)]=h
    rows={r['name']:r for r in receipt['jobs']}
    if rows['proof']['solver_status']!='TIMEOUT':raise ValueError('Not the original timeout')
    validate_job(old/'fault','negative',rows['fault']['returncode'],rows['fault']['solver_status'])
    validate_job(old/'cover','cover',rows['cover']['returncode'],rows['cover']['solver_status'])
    modules=json.loads((old/'proof/model/design.json').read_text())['modules']
    matches=[m for m in modules if m['name']=='SramOwnershipFormal']
    if len(matches)!=1:raise ValueError('Unexpected prepared JNY model')
    sorts=matches[0]['cell_sorts']
    step0=dict(cells=sum(len(s['cells']) for s in sorts),
        sequential_bits=sum(int(c['parameters']['WIDTH'],2) for s in sorts for c in s['cells']
            if s['type'] in ('$ff','$dff','$adff','$aldff')),
        memories=sum(len(s['cells']) for s in sorts if 'mem' in s['type']),requested_depth=64,
        last_engine_lines=(old/'proof/engine_0/logfile.txt').read_text().splitlines()[-12:],
        cover_steps=re.findall(r'Reached cover statement.*', (old/'cover/logfile.txt').read_text()),
        relevance='Production full-width March address/count machinery and full CDC state retained; memory read data already arbitrary in the original harness. No new abstraction.')
    result=dict(status='running',input_sha256=inputs,step0=step0,jobs=[],
        assumptions=receipt['assumptions'],scope='Original fourteen safety assertions; quarter/half-depth BMC diagnostics are not proofs. One unchanged-property portfolio, same 120-second cap.')
    script=(old/'proof.sby').read_text()
    if script.count('mode prove')!=1 or script.count('abc pdr')!=1 or script.count('depth 64')!=1:
        raise ValueError('Unexpected original job')
    for name,depth,engines,mode in [('quarter',16,'smtbmc yices','bmc'),('half',32,'smtbmc yices','bmc'),
                                    ('portfolio',64,'smtbmc yices\nsmtbmc z3','prove')]:
        job=out/(name+'.sby')
        job.write_text(script.replace('mode prove','mode '+mode).replace('depth 64','depth '+str(depth)).replace('abc pdr',engines))
        start=time.monotonic()
        with (out/(name+'.log')).open('w') as f:
            try:code=subprocess.run(['sby','-d',str(out/name),str(job)],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,timeout=180).returncode
            except subprocess.TimeoutExpired:code=124
        status=(out/name/'status').read_text().split()[0] if (out/name/'status').exists() else 'ERROR'
        row=dict(name=name,depth=depth,engines=engines,mode=mode,returncode=code,solver_status=status,seconds=time.monotonic()-start)
        result['jobs'].append(row)
        if status=='PASS':
            validate_job(out/name,'proof' if mode=='prove' else 'bounded',code,status)
            row['qualification']='proved' if mode=='prove' else 'bounded diagnostic only'
        elif status in ('TIMEOUT','UNKNOWN'):row['qualification']='unresolved'
        else:
            row['qualification']='failed';result['status']='failed';break
        print(name,row['qualification'],flush=True)
    if result['status']!='failed':result['status']='pass' if result['jobs'][-1].get('qualification')=='proved' else 'unresolved'
    if any(sha(p)!=h for p,h in inputs.items()):result.update(status='failed',error='Inputs changed')
    result['artifact_sha256']={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()}
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result['status']=='pass'

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--previous',required=True);p.add_argument('--output',required=True)
    sys.exit(0 if main(p.parse_args()) else 1)
