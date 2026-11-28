"""Verify or replay the approved ROM repair on the single recorded placement."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from collections import deque

root = Path('/work')
flow = root / 'build/t44/handoff-flow01'
out = root / 'build/t44/handoff-cts03'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--run', action='store_true', help='Execute in a clean replay workspace; otherwise only print the authenticated command')
execute = parser.parse_args().run
stage = flow / 'runs/cts03/01-t44-romrepair'
cfg = flow / 'config.json'
state = flow / 'runs/placement01/05-openroad-globalplacement/state_out.json'
wrapper = root / 'tools/physical/t44_rom_repair.py'
def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

expected = {
    cfg: '3b1fc9183af1ee4cce3345166bbd11cd5d3c285ac32df36650435f612282f005',
    state: '6df414139d419594688ccf3af98ed08c75a8f8629751e178879b315403a5fa37',
    wrapper: 'abeaf89c50fdcebedd3fa849b0bc58f3af4a95602c5b4343d59d9264e8ffc907',
    wrapper.with_suffix('.tcl'): 'e7829ea66e9e77282b0563bc528c466e16bb4aa30db7ecf3532a304c52ac734c',
}
views = {
    'odb': 'be1f994dec0f3d8ed695bd05cef889894c66c9adc59ba02dd54d88b9bfdc8822',
    'sdc': 'ae001c69fbe611872832e409bd821d40b14f2b963fef8653a629be7f0f38557f',
    'json_h': 'c1a737a0804a7e3d3f70d826967a793e617c6aca78c734b6428e51a37437c3ca',
    'def': '9fa59db9c267eb5575e2b9a30f0970e74df27c13deb80afbf6183702ab133cc4',
    'nl': '0468c9dd16e1423fa5a14793cbae3a762a5db509d757ce007ba9772f56cb3e53',
    'pnl': '1bad47f9a525385fd806f3e7ad6352f54e51f0776ac9d7cd1b48ca656ce9befd',
}
if sha(state) != expected[state]:
    raise ValueError('Placement state differs from approved checkpoint')
placement = json.loads(state.read_text())
if set(placement) != set(views) | {'metrics'}:
    raise ValueError('Unrecognized placement views')
expected.update({Path(placement[key]): wanted for key, wanted in views.items()})
inputs = {str(path): sha(path) for path in expected}
for path, wanted in expected.items():
    if inputs[str(path)] != wanted:
        raise ValueError('Changed placement repair dependency: '+str(path))
inputs[str(Path(__file__))] = sha(Path(__file__))
args = [sys.executable, str(wrapper), '--flow', 'T44RomRepair', '--manual-pdk', '--pdk', 'gf180mcuD',
        '--scl', 'gf180mcu_fd_sc_mcu7t5v0', '--pdk-root', str(root/'build/t43/pdk-candidate'),
        '--run-tag', 'cts03', '--with-initial-state', str(state), '--from', 'T44.RomRepair',
        '--to', 'OpenROAD.CTS', str(cfg)]
if not execute:
    print(json.dumps(dict(command=args, input_sha256=inputs), indent=2))
    sys.exit(0)
if (flow/'runs/cts03').exists():
    raise FileExistsError('Preserve the recorded cts03 run')
out.mkdir(exist_ok=False)
start = time.monotonic()
def save(name, row):
    (out/name).write_text(json.dumps(row, indent=2)+'\n')
save('inputs.json',dict(command=args,input_sha256=inputs))
log = stage / 't44-romrepair.log'
tail = deque(maxlen=35)
worker = None
reason = None
current = None
zeros = 0
protected = restored = False
offset = peak = 0
with (out/'flow.log').open('w') as stream:
    p = subprocess.Popen(args, cwd=flow, stdout=stream, stderr=subprocess.STDOUT)
    while p.poll() is None:
        if not worker and stage.exists():
            for path in Path('/proc').glob('[0-9]*'):
                try:
                    if (str(stage/'or_metrics_out.json').encode() in (path/'cmdline').read_bytes().split(b'\0')
                        and (path/'comm').read_text().strip()=='.openroad-wrapp'):
                        worker=path
                        break
                except FileNotFoundError:
                    continue
        if log.exists():
            with log.open('rb') as f:
                f.seek(offset)
                for _ in range(40000):
                    line=f.readline()
                    if not line.endswith(b'\n'):
                        break
                    offset+=len(line)
                    t=line.decode(errors='replace').strip()
                    protected |= 'T44: protected i_chip_core.soc._33681_' in t
                    restored |= 'T44: original protection restored' in t
                    if 'repair net ' in t:
                        current=t
                        zeros=0
                    if 'split length=' in t:
                        zeros=zeros+1 if t.endswith('split length=0.0') else 0
                    tail.append(t)
                    if zeros>=64:
                        reason='64 successive splits displayed as zero on one driver'
                        break
        if worker and worker.exists():
            try:
                status=(worker/'status').read_text()
                rss=next((int(x.split()[1]) for x in status.splitlines() if x.startswith('VmRSS:')),0)
                peak=max(peak,rss)
                if rss>8*1024*1024:
                    reason=reason or 'worker exceeded diagnostic guard of 8 GiB RSS'
                if reason and not (out/'diagnostic.json').exists():
                    if str(stage/'or_metrics_out.json').encode() not in (worker/'cmdline').read_bytes().split(b'\0'):
                        raise RuntimeError('Repair process identity changed')
                    save('diagnostic.json',dict(reason=reason,driver=current,peak_kib=peak,
                         consecutive=zeros,tail=list(tail),seconds=time.monotonic()-start))
                    os.kill(int(worker.name),signal.SIGTERM)
            except FileNotFoundError:
                pass
        time.sleep(.1)
ok = p.returncode==0 and protected and restored and not reason
save('result.json',dict(status='flow_completed_unqualified' if ok else 'failed',returncode=p.returncode,
     reason=reason,protected=protected,restored=restored,peak_kib=peak,command=args,input_sha256=inputs,
     seconds=time.monotonic()-start))
sys.exit(0 if ok else 1)
