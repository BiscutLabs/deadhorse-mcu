"""Join STA electrical reports to complete combinational fan-in of async pins.

The conservative cone includes all digital inputs of each combinational
driver. Sequential Q, analog/memory macros and input pads are boundaries.
For an input pad, include its external PAD net. List boundary master types.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import odb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.physical.scan_cells import groups


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


KINDS = {'max slew': 'Slew', 'max capacitance': 'Capacitance', 'max fanout': 'Fanout'}


def violations(lines):
    """OpenSTA's -violators emits no section when a check has no violations."""
    result = []
    sections = set()
    kind = None
    state = 'start'
    for line in lines:
        if not line.strip():
            continue
        if line in KINDS:
            if line in sections or state not in ('start', 'rows'):
                raise ValueError('Repeated or truncated electrical section')
            sections.add(line)
            kind, state = line, 'labels'
        elif state == 'labels' and line.split() == ['Pin', 'Limit', KINDS[kind], 'Slack']:
            state = 'rule'
        elif state == 'rule' and re.fullmatch(r'-+', line):
            state = 'first'
        elif state in ('first', 'rows'):
            fields = line.split()
            # OpenSTA leaves the Slack column blank for some fanout violations.
            if fields[-1] != '(VIOLATED)' or len(fields) not in ((4,5) if kind == 'max fanout' else (5,)):
                raise ValueError(f'Malformed electrical row {line}')
            if not all(re.fullmatch(r'-?\d+(\.\d+)?', number) for number in fields[1:-1]):
                raise ValueError(f'Invalid electrical numbers {line}')
            result.append((kind, fields[0], *fields[1:-1]))
            state = 'rows'
        else:
            raise ValueError(f'Unexpected electrical report line {line}')
    if state not in ('start', 'rows'):
        raise ValueError('Truncated electrical section')
    return result


def repeat_electrical(dest, script, original, command):
    """Reconcile an independent, completed call for each of the three kinds."""
    dest.mkdir()
    marker = 'estimate_parasitics -placement\n'
    source = script.read_text()
    assert source.count(marker) == 1
    setup = source.split(marker)[0].replace(str(script.parent), str(dest)) + marker
    cmds = [setup]
    for kind in KINDS:
        name = kind.replace(' ', '_')
        cmds.extend([f'report_check_types -{name} -violators -no_line_splits -digits 6 > {{{dest}/{name}.rpt}}',
                     f'puts T44_COMPLETED_{name}'])
    path = dest/'repeat.tcl'
    path.write_text('\n'.join(cmds)+'\n')
    assert command[:-1] == ['openroad','-exit','-threads','8'] and Path(command[-1]) == script
    with (dest/'repeat.log').open('w') as f:
        subprocess.run([*command[:-1],str(path)],stdout=f,stderr=subprocess.STDOUT,check=True)
    lines = (dest/'repeat.log').read_text().splitlines()
    assert not any(line.startswith(('Error:', '[ERROR')) for line in lines)
    fresh = []
    for kind in KINDS:
        name = kind.replace(' ', '_')
        assert lines.count('T44_COMPLETED_'+name) == 1
        rows = violations((dest/(name+'.rpt')).read_text().splitlines())
        assert all(r[0] == kind for r in rows)
        fresh.extend(rows)
    if Counter(fresh) != Counter(violations(original.read_text().splitlines())):
        raise ValueError('Incomplete or different aggregate electrical report')
    return fresh


def exercise_parser():
    section = ['max slew', 'Pin Limit Slew Slack', '------']
    valid = section + ['driver/Z 3.0 4.0 -1.0 (VIOLATED)']
    assert violations(valid) == [('max slew','driver/Z','3.0','4.0','-1.0')]
    for defective in (section, valid+valid, section+['driver/Z', '3.0 4.0 -1.0 (VIOLATED)'],
                      ['max slew','Pin Limit Fanout Slack'], section+['driver/Z (VIOLATED)']):
        try:
            violations(defective)
        except ValueError:
            continue
        raise AssertionError('Malformed electrical report accepted')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--inventory', required=True, type=Path)
    p.add_argument('--screen', action='append', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    args = p.parse_args()
    exercise_parser()
    start = time.monotonic()
    out = (ROOT / args.output).resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(exist_ok=False)
    files = {}
    def bind(path, expected=None):
        path = (ROOT/path).resolve()
        h = sha(path)
        assert expected is None or h == expected, path
        files[str(path)] = h
        return path
    bind(__file__)
    inventory = json.loads(bind(args.inventory/'result.json').read_text())
    assert inventory['status'] == 'measured_inventory'
    for path, h in inventory['input_sha256'].items():
        bind(path, h)
    pins = json.loads(bind(args.inventory/'pins.json', inventory['artifact_sha256']['pins.json']).read_text())
    dbpath, = [Path(path) for path in files if path.endswith('.odb')]
    liberty, = [Path(path) for path in files if path.endswith('.lib')]
    assert str(Path('/proc/self/exe').resolve()) in inventory['input_sha256']
    bind(shutil.which('openroad'))
    models = dict(groups(liberty.read_text(),'cell'))
    sequential = {typ for typ,body in models.items() if list(groups(body,'ff')) or list(groups(body,'latch'))}
    db = odb.dbDatabase.create()
    odb.read_db(db,str(dbpath))
    block = db.getChip().getBlock()
    nets = set()
    terminals = set()
    cuts = Counter()
    todo = [block.findNet(name) for name in {p['net'] for p in pins}]
    while todo:
        net = todo.pop()
        assert net
        if net.getName() in nets:
            continue
        nets.add(net.getName())
        terminals.update(t.getName() for t in net.getBTerms())
        for t in net.getITerms():
            inst, mterm = t.getInst(), t.getMTerm()
            terminals.add(inst.getName()+'/'+mterm.getName())
            if str(mterm.getIoType()) != 'OUTPUT':
                continue
            typ = inst.getMaster().getName()
            if typ in sequential or typ not in models:
                if typ not in sequential and typ not in ('gf180mcu_fd_io__in_c','gf180mcu_fd_io__bi_24t','PorBrownoutMacro'):
                    raise ValueError('Unknown boundary '+typ)
                cuts[typ] += 1
                if typ.startswith('gf180mcu_fd_io__'):
                    pad = inst.findITerm('PAD')
                    if pad and pad.getNet():
                        todo.append(pad.getNet())
                continue
            for iterm in inst.getITerms():
                pin = iterm.getMTerm()
                if str(pin.getIoType())=='INPUT' and str(pin.getSigType()) not in ('POWER','GROUND') and iterm.getNet():
                    todo.append(iterm.getNet())
    observations = {}
    totals = {}
    for directory in args.screen:
        screen = json.loads(bind(directory/'result.json').read_text())
        assert screen['status'] == 'measured_raw_not_qualified'
        assert screen['corner'] in ('max_ss_125C_3v00','min_ff_n40C_3v60')
        for path,h in screen['input_sha256'].items():
            bind(path,h)
        assert screen['input_sha256'][str(dbpath)] == files[str(dbpath)]
        for mode in ('rc','external'):
            rel = mode+'/electrical.rpt'
            original = bind(directory/rel, screen['artifact_sha256'][rel])
            def artifact(name):
                return bind(directory/mode/name,screen['artifact_sha256'][mode+'/'+name])
            key = screen['corner']+'/'+mode
            assert key not in observations
            dest = out/(screen['corner']+'-'+mode)
            rows = repeat_electrical(dest, artifact('reset.tcl'), original,
                                     json.loads(artifact('process.json').read_text())['command'])
            observations[key] = [r for r in rows if r[1] in terminals]
            totals[key] = {kind:sum(row[0]==kind for row in rows) for kind in KINDS}
            for p in dest.iterdir():
                bind(p)
    assert len(observations)==4 and all(sha(Path(p))==h for p,h in files.items())
    (out/'result.json').write_text(json.dumps(dict(status='measured_electrical_cone',
        nets=len(nets),pins=len(terminals),boundaries=cuts,rows=observations,all_violations=totals,
        input_sha256=files,seconds=time.monotonic()-start),indent=2))
    print({k:len(v) for k,v in observations.items()})


if __name__ == '__main__':
    main()
