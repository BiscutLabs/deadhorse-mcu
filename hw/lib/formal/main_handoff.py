"""Compare actual old and new main release sequences, including stopped clocks."""
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from tools.formal import prove_block, validate_job


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    out = (ROOT/parser.parse_args().output).resolve()
    out.relative_to(ROOT/'build')
    if out.exists():
        raise ValueError('Keep previous proof evidence')
    sources = [Path(__file__), Path(__file__).with_name('MainHandoffFormal.scala'),
               ROOT/'hw/top/reference/src/main/scala/deadhorse/top/SocResetDomains.scala',
               ROOT/'hw/lib/src/main/scala/deadhorse/lib/ResetDistribution.scala',
               ROOT/'hw/lib/src/main/scala/deadhorse/lib/Cdc.scala',
               ROOT/'tools/formal.py',ROOT/'tools/env/lock.json',ROOT/'tools/sbt.py',ROOT/'build.sbt']
    inputs = {str(p):sha(p) for p in sources}
    # Concurrent Scala suites hold the repository's compile lock for their
    # entire run. Wait outside the emission budget as in the flight runner.
    start = time.monotonic()
    with (ROOT/'build/sbt/compile.lock').open('a') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
    queued = time.monotonic()-start
    result = prove_block('main_handoff','MainHandoffFormal','deadhorse.lib.EmitMainHandoffFormal',
                         out,2,2,multiclock=True,depth=48,cover_engines='btor btormc',
                         negative_engines='btor btormc')
    try:
        if result['status'] == 'pass':
            fault = out/'missingClear'
            cfg = out/'missingClear.sby'
            template, _ = (out/'corrupt.sby').read_text().split('[files]\n')
            hdl = sorted((out/'emit/missingClear').glob('*.sv'))
            assert hdl
            lines = template.splitlines()
            line, = [i for i,s in enumerate(lines) if s.startswith('read_slang --top ')]
            lines[line] = 'read_slang --top MainHandoffFormal '+' '.join(p.name for p in hdl)
            cfg.write_text('\n'.join(lines)+'\n[files]\n'+'\n'.join(map(str,hdl))+'\n')
            cmd = ['sby','-d',str(fault),str(cfg)]
            before = time.monotonic()
            with (out/'missingClear.log').open('w') as stream:
                code = subprocess.run(cmd,stdout=stream,stderr=subprocess.STDOUT,timeout=180).returncode
            status = (fault/'status').read_text().split()[0]
            validate_job(fault,'negative',code,status)
            result['runs'].append(dict(command=cmd,returncode=code,status=status,seconds=time.monotonic()-before))
    except Exception as error:
        result.update(status='failed',error=str(error))
        raise
    finally:
        if any(sha(Path(p)) != h for p,h in inputs.items()):
            result.update(status='failed',error='Proof input changed')
        result.update(source_sha256=inputs,compile_queue_seconds=queued,
                      artifact_sha256={str(p.relative_to(out)):sha(p) for p in out.rglob('*')
                                       if p.is_file() and p != out/'result.json'},
                      scope='Two release pipelines on arbitrary whole gated pulses. '
                            'Separate four-state simulation checks cold assertion. Physical clock timing requires STA.')
        (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result['status'] == 'pass'


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
