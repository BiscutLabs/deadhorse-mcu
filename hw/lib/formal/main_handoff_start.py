"""Check the emitted SoC handoffs with the divider parked high and low."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[3]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--map', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    out = (ROOT / args.output).resolve()
    out.relative_to(ROOT / 'build')
    out.mkdir(parents=True, exist_ok=False)
    mapping = (ROOT / args.map / 'result.json').resolve()
    receipt = json.loads(mapping.read_text())
    assert receipt['status'] == 'mapped'
    inputs = {str(ROOT / p): h for p, h in receipt['emitted_sha256'].items()}
    top, = [Path(p) for p in inputs if Path(p).name == 'SocResetDomains.sv']
    vpi = Path(__file__).with_suffix('.c')
    for p in [mapping, Path(__file__), vpi, ROOT/'tools/env/lock.json',
              *(Path(shutil.which(t)).resolve() for t in ('iverilog-vpi','iverilog','vvp'))]:
        inputs[str(p)] = digest(p)
    def verify():
        assert all(digest(Path(p)) == h for p, h in inputs.items())
    verify()
    runs = []
    def run(label, cmd, phase=None):
        start = time.monotonic()
        env = dict(os.environ)
        if phase is not None:
            env['T44_PARKED_HIGH'] = str(phase)
        r = subprocess.run(cmd, cwd=out, env=env, text=True, capture_output=True, timeout=120)
        log = r.stdout + r.stderr
        (out/(label+'.log')).write_text(log)
        runs.append(dict(command=cmd, seconds=time.monotonic()-start, phase=phase, returncode=r.returncode))
        assert r.returncode == 0 and 'FAIL' not in log, log
        return log
    try:
        run('vpi',['iverilog-vpi',str(vpi)])
        run('compile',['iverilog','-g2012','-s','SocResetDomains','-y',str(top.parent),
                       '-Y','.sv','-M','all=deps','-o','owner.vvp',str(top)])
        dependencies = (out/'deps').read_text().splitlines()
        assert dependencies and all(str(Path(p).resolve()) in inputs for p in dependencies)
        for phase in (0,1):
            assert 'PASS handoff 53 vectors' in run('phase-'+str(phase),
                ['vvp','-M.','-mmain_handoff_start','owner.vvp'],phase)
        verify()
        status = 'pass'
    except Exception:
        status = 'failed'
        raise
    finally:
        (out/'result.json').write_text(json.dumps(dict(status=status,runs=runs,input_sha256=inputs,
            artifact_sha256={p.name:digest(p) for p in out.iterdir() if p.is_file()},
            scope='Four-state production reset owner outputs during startup, permit changes and stopped-clock assertion.'),indent=2))
    print('PASS parked high and low, production reset owner')


if __name__ == '__main__':
    main()
