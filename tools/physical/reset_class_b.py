"""Certify the mapped reset-release stage pairs eligible for T44 class B.

Run in the pinned RTL environment. Use the separate ODB/STA replay to
qualify physical endpoints and measure the effect of individual exceptions.
"""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
SOC = 'i_chip_core.soc.'


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def check_primitive(module):
    """Exhaustive transition equations of the actual emitted scalar primitive."""
    ports = module['ports']
    has_permit = 'permit' in ports
    expected = {'clk', 'released', 'reset_n'}
    if has_permit:
        expected.update(('permit', 'releasePending'))
    assert set(ports) == expected
    cells = list(module['cells'].values())
    assert len(cells) == 2
    bits = {key: value['bits'] for key, value in ports.items()}
    for cell in cells:
        assert cell['type'] == '$adff'
        params = {k: int(v, 2) for k, v in cell['parameters'].items()}
        assert params == dict(ARST_POLARITY=0, ARST_VALUE=0, CLK_POLARITY=1, WIDTH=1)
        assert cell['connections']['CLK'] == bits['clk']
        assert cell['connections']['ARST'] == bits['reset_n']
    first, = [c['connections'] for c in cells if c['connections']['D'] == bits.get('permit', ['1'])]
    second, = [c['connections'] for c in cells if c['connections']['D'] == first['Q']]
    assert second['Q'] == bits['released'] and first['Q'] != second['Q']
    if has_permit:
        assert bits['releasePending'] == first['Q']
    return has_permit


def check_primitive_files(sources, out, inputs):
    yosys = Path(shutil.which('yosys')).resolve()
    inputs[str(yosys)] = sha(yosys)
    permits = {}
    for index, source in enumerate(sorted(sources)):
        path = ROOT/source
        assert inputs[str(path)] == sha(path), path
        top = path.stem
        name = f'primitive-{index}'
        ys = out/(name+'.ys')
        ys.write_text(f'read_verilog -sv "{path}"\nhierarchy -check -top {top}\n'
                      f'proc; opt; check -assert\nwrite_json {out/(name+".json")}\n')
        with (out/(name+'.log')).open('w') as log:
            subprocess.run([str(yosys), '-Q', '-s', str(ys)], stdout=log, stderr=subprocess.STDOUT, check=True)
        module = json.loads((out/(name+'.json')).read_text())['modules'][top]
        permits[source] = check_primitive(module)
    return permits


def release_source(cell):
    source = cell.get('attributes', {}).get('src', '').partition(':')[0]
    if re.fullmatch(r'ResetRelease(?:_\d+)?\.sv', Path(source).name):
        return source
    return None


def stage_pairs(canonical, candidates, permits):
    cells = canonical['cells']
    aliases = defaultdict(list)
    for name, data in canonical['netnames'].items():
        if len(data['bits']) == 1:
            aliases[data['bits'][0]].append(name)
    stages = {name: c for name, c in cells.items() if release_source(c) in permits}
    by_data = defaultdict(list)
    for name, cell in stages.items():
        c = cell['connections']
        assert set(c) in ({'CLK', 'RN', 'Q', 'D'}, {'CLKN', 'RN', 'Q', 'D'})
        by_data[c['D'][0]].append(name)
    drivers = defaultdict(list)
    for name, cell in cells.items():
        for pin, direction in cell['port_directions'].items():
            if direction == 'output':
                for bit in cell['connections'][pin]:
                    drivers[bit].append((name, pin))

    def reset_origin(bit):
        visited = set()
        inverted = False
        while bit in drivers:
            (name, pin), = drivers[bit]
            cell = cells[name]
            if not re.fullmatch(r'gf180mcu_fd_sc_mcu7t5v0__(buf|inv)_\d+', cell['type']):
                break
            assert bit not in visited
            visited.add(bit)
            inverted ^= '__inv_' in cell['type']
            bit, = cell['connections']['I']
        return bit, inverted

    # The production integration preserves explicit aliases on both qualified
    # permits. The first stage is also observed as warm history on AON.
    qualified = {
        'resetDomains.aon.permit': ('_resetDomains_released_warmAonPending', '_resetDomains_released_warmAon'),
        'resetDomains.released_warmMain_r.permit': ('resetDomains.released_warmMain_r.first',
                                                   'resetDomains._released_warmMain_r_released'),
    }
    pairs = {}
    for a, first in stages.items():
        source = release_source(first)
        data, = first['connections']['D']
        permit = None
        if permits[source]:
            keys = set(aliases[data]) & qualified.keys()
            if not keys:
                continue
            permit, = keys
        elif data != '1':
            continue
        peers = [b for b in by_data[first['connections']['Q'][0]] if release_source(stages[b]) == source]
        if not peers and SOC+a+'/RN' not in candidates:
            continue
        b, = peers
        pins = [SOC+a+'/RN', SOC+b+'/RN']
        if not set(pins) & candidates:
            continue
        assert set(pins) <= candidates and not set(pins) & pairs.keys()
        second = stages[b]
        first_ports = first['connections']
        second_ports = second['connections']
        clock = 'CLK' if 'CLK' in first_ports else 'CLKN'
        assert second_ports[clock] == first_ports[clock]
        assert reset_origin(first_ports['RN'][0]) == reset_origin(second_ports['RN'][0])
        if permit:
            for cell, alias in zip((first, second), qualified[permit]):
                assert alias in aliases[cell['connections']['Q'][0]]
        witness = dict(first=SOC+a, second=SOC+b, clock_pin=clock, source=source, permit=permit)
        for pin in pins:
            pairs[pin] = witness
    if pairs.keys() != candidates:
        raise ValueError('Candidate includes ordinary, missing or ambiguous stage: '+str(candidates-pairs.keys()))
    return pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('manifest', 'inventory', 'output'):
        parser.add_argument('--'+name, required=True, type=Path)
    args = parser.parse_args()
    out = (ROOT/args.output).resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(exist_ok=False, parents=True)
    start_time = time.monotonic()
    manifest_file = (ROOT/args.manifest).resolve()
    inventory_file = (ROOT/args.inventory).resolve()
    manifest = json.loads(manifest_file.read_text())
    inventory = json.loads(inventory_file.read_text())
    assert manifest['status'] == 'diagnostic_partial_classification'
    assert inventory['status'] == 'diagnostic_source_inventory'
    inputs = {str(Path(__file__).resolve()): sha(__file__), str(manifest_file): sha(manifest_file),
              str(inventory_file): sha(inventory_file)}
    assert inventory['input_sha256'][str(manifest_file)] == inputs[str(manifest_file)]
    for table in (manifest['input_sha256'], manifest['production_evidence_sha256'], inventory['input_sha256']):
        for name, digest in table.items():
            path = (ROOT/name).resolve()
            assert inputs.setdefault(str(path), digest) == digest
    assert all(sha(path) == digest for path, digest in inputs.items())
    map_file, = [Path(p) for p in inventory['input_sha256'] if p.endswith('/canonical.json')]
    canonical = json.loads(map_file.read_text())['modules']['DeadhorseSoc']
    selected = [r for r in inventory['pairs'] if r['category'] in ('foreign', 'input')]
    ends = {r['end'] for r in selected}
    assert all(manifest['rows'][end]['classification'] == 'unclassified'
               and manifest['rows'][end]['active_level'] == 0 for end in ends)
    sources = {release_source(canonical['cells'][end.removeprefix(SOC).rsplit('/', 1)[0]]) for end in ends}
    assert None not in sources
    permits = check_primitive_files(sources, out, inputs)
    pairs = stage_pairs(canonical, ends, permits)
    ordinary = next(end for end,row in manifest['rows'].items() if row['classification']=='C')
    try:
        stage_pairs(canonical, ends | {ordinary}, permits)
    except (AssertionError, ValueError, KeyError):
        pass
    else:
        raise ValueError('Ordinary reset pin was accepted as a synchronizer')
    assert all(sha(path) == digest for path, digest in inputs.items())
    result = dict(status='structural class B', inputs=inputs, inventory_sha256=sha(inventory_file),
                  manifest_sha256=sha(manifest_file), pairs=pairs, contributions=selected,
                  controls=['ordinary excluded pin rejected'], seconds=time.monotonic()-start_time)
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(f'{len(selected)} contributions to {len(ends)} stage pins')


if __name__ == '__main__':
    main()
