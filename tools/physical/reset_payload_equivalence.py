"""Two-copy reset independence on emitted production modules, with reset faults.

The reference is the sealed pre-T44 production emission. No internal state is
assumed equal. Only existing valid-qualified bridge payload ports are masked.
All register-map responses, serial pins and control outputs are compared.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.formal import validate_job

CASES = {
    'BridgeTarget': ('replyPending', 'responsePush'),
    'SpiHost': ('state', 'cs_n'),
    'AonSpi': ('active', 'cs_n'),
    'Uart': ('rxBusy', 'dmaRxRequest'),
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mask_bridge(module):
    """Existing FIFO push and LocalBus req qualify payload, not control."""
    vectors = [n['bits'] for n in module['netnames'].values()] + [p['bits'] for p in module['ports'].values()]
    vectors += [bits for c in module['cells'].values() for bits in c['connections'].values()]
    serial = max(b for bits in vectors for b in bits if isinstance(b, int)) + 1
    for name, port in module['ports'].items():
        enable = 'responsePush' if name == 'responseData' else 'target_req' if name.startswith('target_bits_') else None
        if enable is None:
            continue
        bits = port['bits']; width = len(bits); result = list(range(serial, serial + width)); serial += width
        module['cells']['t44_mask_' + name] = dict(
            type='$mux', parameters={'WIDTH': format(width, '032b')}, attributes={},
            port_directions={'A': 'input', 'B': 'input', 'S': 'input', 'Y': 'output'},
            connections={'A': ['0'] * width, 'B': bits, 'S': module['ports'][enable]['bits'], 'Y': result})
        port['bits'] = result
        module['netnames'][name]['bits'] = result


def main(args):
    out = (ROOT / args.output).resolve(); out.relative_to(ROOT / 'build'); out.mkdir(parents=True, exist_ok=False)
    before = (ROOT / args.before).resolve(); after = (ROOT / args.after).resolve()
    for p in (before, after): p.relative_to(ROOT / 'build')
    seal = json.loads((ROOT / args.seal).read_text())
    if seal['status'] != 'pass': raise ValueError('Reference context seal is not passing')
    sources = {label: sorted(path.glob('*.sv')) for label, path in [('before', before), ('after', after)]}
    if not all(sources.values()): raise ValueError('Missing complete emission')
    # Exact pre-RTL HDL bytes, authenticated by the independently reviewed seal.
    for p in sources['before']:
        key = p.relative_to(ROOT).as_posix()
        if seal['input_sha256'].get(str(p)) != sha(p): raise ValueError('Unsealed reference HDL: ' + key)
    hashes = {p.relative_to(ROOT).as_posix(): sha(p) for files in sources.values() for p in files}
    hashes.update({args.seal: sha(ROOT / args.seal), 'tools/physical/reset_payload_equivalence.py': sha(Path(__file__))})
    receipt = dict(status='running', command=sys.argv, source_sha256=hashes, jobs=[],
                   assumptions=['Both copies receive identical arbitrary inputs; reset_n is low initially and arbitrary thereafter.'],
                   scope='Unbounded two-copy observable equality; original versus resetless payload; no state-equality assumptions.',
                   masks={'BridgeTarget': 'responseData only while responsePush; target_bits_* only while target_req; existing interfaces.'})
    started = time.monotonic()
    def run(command, log, cap=120):
        begin = time.monotonic()
        with log.open('w') as f:
            try: code = subprocess.run(command, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, timeout=cap).returncode
            except subprocess.TimeoutExpired: code = 124
        row = dict(command=command, returncode=code, seconds=time.monotonic()-begin, log=log.relative_to(out).as_posix())
        receipt['jobs'].append(row)
        return row
    try:
        for top in args.cases:
            directory = out / top; directory.mkdir()
            for side, files in sources.items():
                script = directory / (side + '.ys')
                script.write_text('\n'.join([
                    f'read_slang --top {top} -DSYNTHESIS ' + ' '.join(map(str, files)),
                    f'prep -top {top} -flatten', 'memory_map', 'opt_clean', 'check -assert',
                    f'write_json {directory}/{side}-raw.json', '']))
                row = run(['yosys', '-Q', '-T', '-s', str(script)], directory / (side + '.log'))
                if row['returncode']: raise ValueError(top + ' elaboration failed')
                module = json.loads((directory / (side + '-raw.json')).read_text())['modules'][top]
                if top == 'BridgeTarget': mask_bridge(module)
                module.get('attributes', {}).pop('top', None)
                (directory / (side + '.json')).write_text(json.dumps({'modules': {side: module}}))
            candidate = json.loads((directory / 'after.json').read_text())['modules']['after']
            fault = copy.deepcopy(candidate)
            bits = fault['netnames'][CASES[top][0]]['bits']
            cells = [c for c in fault['cells'].values() if c['type'] in ('$adff', '$aldff') and c['connections']['Q'] == bits]
            if len(cells) != 1: raise ValueError('Missing exact reset-control fault identity: ' + top)
            cell = cells[0]
            if cell['type'] == '$adff':
                for k in ('ARST_POLARITY', 'ARST_VALUE'): del cell['parameters'][k]
                pins = ('ARST',)
            else:
                if cell['connections']['AD'] != ['0'] * len(bits): raise ValueError('Fault is not a reset-to-zero control')
                del cell['parameters']['ALOAD_POLARITY']; pins = ('AD', 'ALOAD')
            cell['type'] = '$dff'
            for pin in pins:
                del cell['connections'][pin]; del cell['port_directions'][pin]
            (directory / 'fault.json').write_text(json.dumps({'modules': {'after': fault}}))
            for name, mode in [('correct', 'prove'), ('valid-reset-removed', 'bmc')]:
                job = directory / (name + '.sby')
                job.write_text('\n'.join([
                    '[options]', 'mode ' + mode, 'depth 32', 'timeout 120', '[engines]',
                    'abc pdr' if mode == 'prove' else 'btor btormc', '[script]',
                    'read_json before.json', 'read_json candidate.json',
                    'miter -equiv -make_assert -flatten before after ResetPayloadMiter',
                    'prep -top ResetPayloadMiter', 'check -assert', 'select -assert-count 1 t:$assert',
                    "fminit -seq in_reset_n 0,'z", 'async2sync',
                    '[files]', 'before.json ' + str(directory / 'before.json'),
                    'candidate.json ' + str(directory / ('after.json' if name == 'correct' else 'fault.json')), '']))
                row = run(['sby', '-d', str(directory/name), str(job)], directory/(name+'.log'), cap=150)
                status_file = directory/name/'status'
                status = status_file.read_text().split()[0] if status_file.exists() else 'ERROR'
                row.update(case=top, variant=name, mode=mode, solver_status=status)
                if status == 'TIMEOUT':
                    row['status'] = 'unresolved'
                else:
                    validate_job(directory/name, 'proof' if mode == 'prove' else 'negative', row['returncode'], status)
                    row['status'] = 'proved' if mode == 'prove' else 'fault_rejected'
                print(top, name, row['status'], flush=True)
                if status not in ('PASS', 'FAIL', 'TIMEOUT'): raise ValueError('Invalid solver result')
        if any(sha(ROOT/p) != h for p, h in hashes.items()): raise ValueError('Inputs changed during proof')
        receipt['status'] = 'unresolved' if any(j.get('status') == 'unresolved' for j in receipt['jobs']) else 'pass'
    except Exception as exc:
        receipt.update(status='failed', error=str(exc))
    receipt['seconds'] = time.monotonic()-started
    receipt['artifact_sha256'] = {p.relative_to(out).as_posix(): sha(p) for p in out.rglob('*') if p.is_file()}
    (out/'result.json').write_text(json.dumps(receipt, indent=2)+'\n')
    print(receipt['status'].upper(), receipt.get('error',''), flush=True)
    return receipt['status'] == 'pass'


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--before', required=True); p.add_argument('--after', required=True)
    p.add_argument('--seal', required=True); p.add_argument('--output', required=True)
    p.add_argument('--cases', nargs='+', choices=CASES, default=list(CASES))
    sys.exit(0 if main(p.parse_args()) else 1)
