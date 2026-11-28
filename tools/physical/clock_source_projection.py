"""Verify the T45 clock substitution against the parent SoC at every child pin."""
import argparse
import hashlib
import json
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def observe(mod, backup, candidate):
    sources, sinks, drivers, children = {}, {}, {}, {}
    for name, port in mod['ports'].items():
        for index, bit in enumerate(port['bits']):
            key = ('port', name, index)
            if port['direction'] in ('input', 'inout'):
                sources[bit] = key
                if name == 'clockSourceSelect':
                    sources[bit] = str(int(backup))
                if name == 'oscIn' and backup and not candidate:
                    sources[bit] = ('port', 'extClockIn', index)
            else:
                sinks[key] = bit
    for name, cell in mod['cells'].items():
        kind = cell['type']
        if kind.startswith('$'):
            if kind not in ('$buf', '$and', '$or', '$mux'):
                raise ValueError('Unsupported top-level expression: ' + kind)
            for i, bit in enumerate(cell['connections']['Y']):
                if bit in drivers or bit in sources:
                    raise ValueError('Multiple top-level drivers')
                drivers[bit] = (cell, i)
            continue
        children[name] = (kind, cell['parameters'], cell['port_directions'])
        for port, bits in cell['connections'].items():
            for index, bit in enumerate(bits):
                key = ('child', name, port, index)
                if cell['port_directions'][port] == 'output':
                    if bit in drivers or bit in sources:
                        raise ValueError('Multiple child output drivers')
                    sources[bit] = key
                else:
                    sinks[key] = bit

    @cache
    def expression(bit):
        if not isinstance(bit, int):
            return bit
        if bit in sources:
            return sources[bit]
        cell, i = drivers[bit]
        pins, kind = cell['connections'], cell['type']
        if kind == '$mux':
            s = expression(pins['S'][0])
            if s not in ('0', '1'):
                raise ValueError('Source select did not resolve to a static strap')
            return expression(pins['AB'[int(s)]][i])
        if any(len(pins[p]) != len(pins['Y']) for p in pins if p != 'Y'):
            raise ValueError('Unexpected width conversion in top-level expression')
        a = expression(pins['A'][i])
        return a if kind == '$buf' else (kind, a, expression(pins['B'][i]))

    return children, {key: expression(bit) for key, bit in sinks.items()}


def load(base):
    receipt = json.loads((base / 'map/result.json').read_bytes())
    hierarchy = base / 'map/hier.json'
    if digest(hierarchy) != receipt['checkpoint_sha256']['hier.json']:
        raise ValueError('Hierarchy differs from mapped receipt')
    files = {(ROOT/k).relative_to(base.resolve()/'emit').as_posix(): v for k,v in receipt['emitted_sha256'].items()}
    if any(digest(base / 'emit' / name) != value for name, value in files.items()):
        raise ValueError('Changed emitted source')
    return json.loads(hierarchy.read_bytes())['modules']['DeadhorseSoc'], files, digest(hierarchy)


def projection(parent_dir, candidate_dir, chip_dir):
    parent, old_files, parent_hash = load(parent_dir)
    candidate, files, candidate_hash = load(candidate_dir)
    if old_files.keys() != files.keys() or {n for n in files if files[n] != old_files[n]} != {'DeadhorseSoc.sv'}:
        raise ValueError('Production change outside SoC clock boundary')
    if set(candidate['ports']) - set(parent['ports']) != {'extClockIn', 'clockSourceSelect'}:
        raise ValueError('Unexpected production ports')
    for n, port in parent['ports'].items():
        if (port['direction'], len(port['bits'])) != (candidate['ports'][n]['direction'], len(candidate['ports'][n]['bits'])):
            raise ValueError('Changed port shape: ' + n)
    old_children, primary = observe(parent, False, False)
    _, backup = observe(parent, True, False)
    changes = [key for key in primary if primary[key] != backup[key]]
    expected = {('child', child, port, 0) for child, port in
                [('clocks', 'oscIn'), ('digital', 'i1_usbClock'), ('resetDomains', 'sourceClock')]}
    if set(changes) != expected:
        raise ValueError('Unexpected primary clock consumers')
    for mode in (False, True):
        children, observed = observe(candidate, mode, True)
        if children != old_children or observed != (backup if mode else primary):
            raise ValueError('Clock substitution changes another functional pin')
        if observed == (primary if mode else backup):
            raise ValueError('Incorrect strap polarity escaped')
    r = json.loads((chip_dir / 'result.json').read_bytes())
    canonical = candidate_dir/'map/canonical.json'
    if (r['status'] != 'pass' or r['input_sha256'][canonical.resolve().relative_to(ROOT).as_posix()] != digest(canonical)
            or r['artifact_sha256']['mapped.json'] != digest(chip_dir/'mapped.json')):
        raise ValueError('Candidate pad assembly does not match the source-mapped candidate')
    chip = json.loads((chip_dir/'mapped.json').read_bytes())['modules']['chip_top']
    ports = chip['ports']
    mux_inputs = {}
    pads = {}
    for name, cell, port, lane, pin in [('clk_pad','in_s','clk_PAD',0,'I0'),
            ('analog[0].pad','in_s','analog_PAD',0,'I1'), ('analog[1].pad','in_c','analog_PAD',1,'S')]:
        pad = chip['cells'][name]
        terms = pad['connections']
        if (pad['type'] != 'gf180mcu_fd_io__' + cell or terms['PAD'] != [ports[port]['bits'][lane]]
                or terms['PU'] != terms['PD'] or terms['PD'] != ['0']
                or terms['VDD'] != terms['DVDD'] or terms['VSS'] != terms['DVSS']
                or terms['VDD'] != ports['VDD']['bits'] or terms['VSS'] != ports['VSS']['bits']):
            raise ValueError('Incorrect package source or pad configuration')
        mux_inputs[pin] = terms['Y']
        pads[pin] = dict(cell=pad['type'], instance=name, port=port if port=='clk_PAD' else f'{port}[{lane}]')
    muxes = [name for name,cell in chip['cells'].items()
             if all(cell['connections'].get(k)==v for k,v in mux_inputs.items())]
    if len(muxes) != 1 or chip['cells'][muxes[0]]['type'] != 'gf180mcu_fd_sc_mcu7t5v0__mux2_1':
        raise ValueError('Missing physical source mux')
    raw = {bits[0]:pin for pin,bits in mux_inputs.items()}
    expected = {(entry['instance'],'Y',pin) for pin,entry in pads.items()}
    expected.update((muxes[0],pin,pin) for pin in pads)
    actual = [(name,terminal,raw[bit]) for name,cell in chip['cells'].items()
              for terminal,bits in cell['connections'].items() for bit in bits if bit in raw]
    if len(actual)!=len(expected) or set(actual)!=expected:
        raise ValueError('Raw receiver has a connection outside the selected clock mux')
    return dict(parent_hierarchy_sha256=parent_hash, candidate_hierarchy_sha256=candidate_hash,
                  unchanged_child_files=len(files)-1, children=len(children), observed_pin_bits=len(primary),
                  selected_clock_sinks=[list(k) for k in sorted(changes)], controls=['opposite-static-strap'],
                  parent_map_receipt_sha256=digest(parent_dir / 'map/result.json'),
                  candidate_map_receipt_sha256=digest(candidate_dir / 'map/result.json'),
                  candidate_chip_sha256=r['artifact_sha256']['mapped.json'], pads=pads, mux=chip['cells'][muxes[0]]['type'])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('parent','candidate','chip','output'):
        p.add_argument('--'+name, required=True, type=Path)
    args = p.parse_args()
    result = projection(args.parent,args.candidate,args.chip)
    args.output.resolve().relative_to(ROOT/'build')
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print('PASS exact clock substitution in both strap modes at every child input and top output')


if __name__ == '__main__':
    main()
