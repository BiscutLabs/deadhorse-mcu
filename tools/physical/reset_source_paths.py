"""Map pending asynchronous pins to individual timed same-domain source contributions.

This inventory selects additional STA queries without adding exceptions.
Foreign sources, pad controls and functional events stay visible as separate
contributions. Source ancestry alone does not qualify a synchronizer.
"""
import argparse
from collections import Counter
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'hw/top/reference/measurements'))
sys.path.insert(0,str(ROOT))
from plan04_screen import clock_manifest


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    out = (ROOT/args.output).resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(parents=True,exist_ok=False)
    path = (ROOT/args.manifest).resolve()
    inputs = {str(p):digest(p) for p in (path,Path(__file__).resolve(),
              ROOT/'hw/top/reference/measurements/plan04_screen.py')}
    manifest = json.loads(path.read_text())
    assert manifest['status'] == 'diagnostic_partial_classification'
    evidence = {}
    for table in ('input_sha256','production_evidence_sha256'):
        for name,h in manifest[table].items():
            p = (ROOT/name).resolve()
            assert evidence.setdefault(p,h)==h and digest(p)==h
    mapped, = [ROOT/name for name in manifest['input_sha256'] if name.endswith('/canonical.json')]
    inputs[str(mapped)] = evidence[mapped]
    module = json.loads(mapped.read_text())['modules']['DeadhorseSoc']
    cells = module['cells']
    clocks = {pin.rsplit('/',1)[0]:domain for pin,domain in clock_manifest(module).items()}
    drivers = {b:(name,pin) for name,c in cells.items() for pin,bs in c['connections'].items()
               if c['port_directions'][pin]=='output' for b in bs}
    ports = {b:name if len(p['bits']) == 1 else f'{name}[{index}]'
             for name,p in module['ports'].items() if p['direction']=='input' for index,b in enumerate(p['bits'])}
    prefix = 'i_chip_core.soc.'

    @lru_cache(None)
    def origins(bit):
        if isinstance(bit,str):
            assert bit in ('0','1')
            return {('constant',bit)}
        if bit not in drivers:
            return {('input',ports[bit])}
        name, pin = drivers[bit]
        c = cells[name]
        if name in clocks:
            return {(clocks[name],prefix+name+'/'+pin)}
        if not c['type'].startswith('gf180mcu_fd_sc_mcu7t5v0__'):
            assert c['type'] == 'PorBrownoutMacro'
            return {('por',prefix+name+'/'+pin)}
        return set().union(*(origins(b) for p,bs in c['connections'].items()
                             if c['port_directions'][p]=='input' for b in bs))

    pairs = []
    distribution = set()
    for pin,row in manifest['rows'].items():
        if row['classification']=='C':
            distribution.add(pin)
            continue
        assert row['classification']=='unclassified'
        name = row['cell'].removeprefix(prefix)
        source = Path(cells[name]['attributes']['src'].split(':')[0]).name
        clock = clocks[name]
        assert clock == row['clock']['domain']
        pulse = source == 'CdcPulseCapture.sv' and row['kind']=='preset'
        for origin, launch in sorted(origins(row['origin_bit'])):
            if origin == clock:
                category = 'same-domain'
                if pulse:
                    # Only the upstream cohort release is a reset contribution.
                    # enable/armed/polarity are functional event contributors.
                    source_name = launch.removeprefix(prefix).rsplit('/',1)[0]
                    src = Path(cells[source_name]['attributes']['src'].split(':')[0]).name
                    if not src.startswith('ResetDistribution'):
                        category = 'functional-event'
            elif origin in ('main','tck','aon','usb'):
                category = 'foreign'
            else:
                category = 'functional-event' if pulse and origin=='input' else origin
            pairs.append(dict(start=launch,end=pin,category=category,clock=clock,
                              source_domain=origin,active_level=row['active_level']))
    assert len({(p['start'],p['end']) for p in pairs}) == len(pairs)
    assert {p['end'] for p in pairs} | distribution == set(manifest['rows'])
    assert all(digest(Path(p))==h for p,h in inputs.items())
    assert all(digest(p)==h for p,h in evidence.items())
    result = dict(status='diagnostic_source_inventory', input_sha256=inputs,production_dependencies=len(evidence),
                  counts=dict(Counter(p['category'] for p in pairs)),pairs=pairs,
                  scope='All pending pin cones, no exceptions. Same-domain selects mandatory physical timing checks; gate compatibility and B qualification are separate.')
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(result['counts'])


if __name__=='__main__':
    main()
