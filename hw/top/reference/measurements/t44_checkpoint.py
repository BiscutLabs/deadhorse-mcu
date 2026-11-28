"""Re-create the three approved T44 clock attachments and coherent physical views.

Run in the pinned native LibreLane shell. This accepts only the recorded cts03
state, checks both ODB identities, and publishes state_out.json after validation.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

from librelane.state import State
from librelane.steps import openroad  # Registers the ODB format with the state validator.


ROOT = Path(__file__).resolve().parents[4]
BASE = ROOT / 'build/t44/handoff-flow01/runs/cts03/04-openroad-cts/state_out.json'
GENERATOR = ROOT / 'tools/physical/t44_local_clock_trial.py'
PARENT = {
    'odb': 'e51eb0d0044a18bdfb4145df3fefb5bc66007a72976c1781e44c287393a236f0',
    'def': '1e04ba535eb7691e56b6d7e7d25b5480f85b1a20d25072eabe6e4805e9312d4b',
    'nl': '95083c052289e8e39290e1568e05253c4a7e404252726534385490f4f2dc74f1',
    'pnl': 'ebf88e284fd1e4d11175e022640f6c0a9eb9858b8df590852b55d344e2ced1c2',
    'sdc': 'ae001c69fbe611872832e409bd821d40b14f2b963fef8653a629be7f0f38557f',
    'json_h': 'c1a737a0804a7e3d3f70d826967a793e617c6aca78c734b6428e51a37437c3ca',
}
CANDIDATE = 'd9ec8ac75adde07a016b284b67c4698ab77753f9aeb991e589361673f7b73584'
STATE = '2c913c83c9695460755308ecab04fe0b37840e6a2da7f9898599efd0b871686b'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def check_netlist(original, candidate, changes):
    expected = original.read_text()
    for change in changes:
        cell, pin = change['sink'].rsplit('/', 1)
        # Check the named formal pin only inside this one instance statement.
        anchor = ' \\' + cell + ' '
        if expected.count(anchor) != 1:
            raise ValueError(f'Missing or ambiguous Verilog instance {cell}')
        start = expected.index(anchor)
        end = expected.index(');', start) + 2
        inst = expected[start:end]
        old = f".{pin}(\\{change['before']} )"
        new = f".{pin}(\\{change['after']} )"
        if inst.count(old) != 1:
            raise ValueError(f'Wrong parent clock on {cell}/{pin}')
        expected = expected[:start] + inst.replace(old, new) + expected[end:]
    if candidate.read_text() != expected:
        raise ValueError(f'Unexpected changes in {candidate.name}')


def check_def(original, candidate, changes):
    nets = {change[field] for change in changes for field in ('before', 'after')}
    # DEF wraps and reorders ITerms when an ITerm moves. Compare every connection
    # on each touched net as a multiset and preserve every other record verbatim.
    pin = re.compile(r'\(\s*([^\s()]+)\s+([^\s()]+)\s*\)')
    blocks = re.compile(r'^    - (' + '|'.join(map(re.escape, sorted(nets))) + r') ([^;]+);', re.M)

    def parse(path):
        incidence = {}
        attributes = {}
        def record(match):
            name, body = match.groups()
            if name in incidence:
                raise ValueError('Duplicate DEF clock net '+name)
            incidence[name] = Counter(pin.findall(body))
            attributes[name] = pin.sub('', body).split()
            return '@checked-clock ' + name
        remainder = blocks.sub(record, path.read_text())
        if incidence.keys() != nets:
            raise ValueError('Missing DEF clock net')
        return remainder, attributes, incidence

    old_rest, old_attrs, expected = parse(original)
    new_rest, new_attrs, actual = parse(candidate)
    for change in changes:
        cell_pin = tuple(change['sink'].rsplit('/', 1))
        origin, target = expected[change['before']], expected[change['after']]
        if origin[cell_pin] != 1 or target[cell_pin]:
            raise ValueError('Wrong DEF parent clock on '+change['sink'])
        del origin[cell_pin]
        target[cell_pin] = 1
    if old_rest != new_rest or old_attrs != new_attrs or expected != actual:
        raise ValueError('Unexpected changes to DEF objects or connectivity')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    start = time.monotonic()
    if args.state.resolve() != BASE or digest(BASE) != STATE:
        raise ValueError('Expected the approved cts03 state')
    parent = json.loads(BASE.read_text())
    if set(parent) != set(PARENT) | {'metrics'}:
        raise ValueError('Unreviewed checkpoint view')
    for name, wanted in PARENT.items():
        if digest(Path(parent[name])) != wanted:
            raise ValueError('Changed parent '+name)
    generator_hash = digest(GENERATOR)
    if generator_hash != 'cfd48db7df2815abf27d150d49e1a7a9d2fcab4e74207c2e22bcce830c1e93b9':
        raise ValueError('Changed clock reattachment generator')
    out = args.output.resolve()
    out.relative_to(ROOT / 'build/t44')
    if not re.fullmatch(r'[/\w.-]+', str(out)):
        raise ValueError('Unsupported Tcl output path')
    out.mkdir(parents=True, exist_ok=False)
    tool = shutil.which('openroad')
    work = out / 'reattachment'
    commands = [[tool, '-python', '-exit', str(GENERATOR), '--output', str(work)]]
    with (out / 'reattachment.log').open('w') as log:
        subprocess.run(commands[0], check=True, stdout=log, stderr=subprocess.STDOUT)
    record = json.loads((work/'trial.json').read_text())
    odb = work/'chip_top.odb'
    if (record['generator'] != generator_hash or record['baseline'] != PARENT['odb']
            or record['candidate'] != CANDIDATE or digest(odb) != CANDIDATE
            or len(record['connections']) != 3):
        raise ValueError('Clock replay differs from the approved checkpoint')
    views = {'odb': odb, 'def': out/'chip_top.def', 'nl': out/'chip_top.nl.v',
             'pnl': out/'chip_top.pnl.v', 'sdc': out/'chip_top.sdc'}
    script = out/'export.tcl'
    script.write_text(f"read_db {{{odb}}}\nwrite_def {{{views['def']}}}\n"
                      f"write_verilog {{{views['nl']}}}\n"
                      f"write_verilog -include_pwr_gnd {{{views['pnl']}}}\n")
    commands.append([tool, '-exit', str(script)])
    with (out/'export.log').open('w') as log:
        subprocess.run(commands[-1], check=True, stdout=log, stderr=subprocess.STDOUT)
    for name in ('nl', 'pnl'):
        check_netlist(Path(parent[name]), views[name], record['connections'])
    check_def(Path(parent['def']), views['def'], record['connections'])
    shutil.copyfile(parent['sdc'], views['sdc'])
    if digest(views['sdc']) != PARENT['sdc']:
        raise ValueError('Changed constraints')
    state = dict({name: str(path) for name, path in views.items()}, metrics={})
    text = json.dumps(state, indent=2)+'\n'
    State.loads(text).validate()
    receipt = dict(status='replayed exact approved post-CTS checkpoint', commands=commands,
                   source=digest(Path(__file__)), parent_state=STATE, parent=PARENT,
                   views={key: digest(path) for key,path in views.items()},
                   unchanged=['SDC (authenticated parent clock and USB constraints)'],
                   omitted=['pre-CTS synthesis hierarchy JSON', 'parent placement and timing metrics'],
                   connections=record['connections'], seconds=time.monotonic()-start)
    (out/'result.json').write_text(json.dumps(receipt, indent=2)+'\n')
    (out/'state_out.json').write_text(text)
    print(f'Verified ODB, DEF and both netlists. {out / "state_out.json"}')


if __name__ == '__main__':
    main()
