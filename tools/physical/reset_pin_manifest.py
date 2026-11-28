"""Conservative reset diagnostic inventory; grants no timing exception.

Only source-bound distribution pins and their direct buffer-only same-domain
consumers acquire class C here. Other pins remain explicitly unclassified.
This is not the complete T44 class audit or a reset signoff receipt.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'hw/top/reference/measurements'))
from plan04_screen import clock_manifest
from tools.physical.reset_distribute import validate_distribution
from tools.physical.scan_cells import groups, model


def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def release_class(launch, capture, active):
    if launch['domain'] != capture['domain']: return 'D'
    if launch['bit'] == capture['bit'] and launch['positive_edge'] == capture['positive_edge'] and active == 0: return 'C'
    return 'unclassified'


def check_handoff(launch, capture, data, reset_origin, parent, actual, expected):
    if not (launch['positive_edge'] and not capture['positive_edge']
            and launch['bit'] == capture['bit'] and launch['domain'] == capture['domain'] == 'main'):
        raise ValueError('Wrong handoff clock or edge')
    if data != ['1'] or reset_origin != parent:
        raise ValueError('Wrong handoff data or parent')
    if not expected or actual != expected:
        raise ValueError('Handoff bypass or unexpected load')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--main-handoff', action='store_true',
                   help='Require both opposite-edge main handoffs and all gated distribution loads')
    for n in ('map', 'chip', 'output'): p.add_argument('--' + n, required=True)
    a = p.parse_args(); start = time.monotonic()
    base, chip, out = [(ROOT / q).resolve() for q in (a.map, a.chip, a.output)]
    out.relative_to(ROOT / 'build'); out.mkdir(parents=True, exist_ok=False)
    receipt = json.loads((base / 'result.json').read_text())
    preparation = json.loads((chip / 'result.json').read_text())
    evidence = {}
    def freeze(path, expected=None):
        path = Path(path).resolve(); digest = sha(path)
        assert expected is None or digest == expected, ('Changed source evidence', str(path))
        evidence[str(path)] = digest
    freeze(base / 'result.json'); freeze(chip / 'result.json')
    for name, h in receipt['reset_distribution']['input_sha256'].items(): freeze(name, h)
    for name, h in receipt['reset_distribution']['artifact_sha256'].items(): freeze(base / name, h)
    for name, h in preparation['input_sha256'].items(): freeze(ROOT / name, h)
    for name, h in preparation['artifact_sha256'].items(): freeze(chip / name, h)
    for module_loaded in list(sys.modules.values()):
        file = getattr(module_loaded, '__file__', None)
        if file and Path(file).resolve().is_relative_to(ROOT) and file.endswith('.py'): freeze(file)
    freeze(__file__); freeze(ROOT / 'phys/gf180-ws-1x1/block-timing.json')
    validate_distribution(base)
    assert preparation['status'] == 'pass'
    assert preparation['input_sha256'][str((base / 'canonical.json').relative_to(ROOT))] == receipt['mapped_sha256']
    for name, h in preparation['artifact_sha256'].items(): assert sha(chip / name) == h
    binding = json.loads((base / 'distribution-binding.json').read_text())
    replication = json.loads((base / 'replication.json').read_text())
    module = json.loads((base / 'canonical.json').read_text())['modules']['DeadhorseSoc']
    cells = module['cells']; domains = clock_manifest(module)
    physical = json.loads((chip / 'physical.json').read_text())['modules']['chip_top']['cells']
    prefix = 'i_chip_core.soc.'
    selected = {n: n for n in binding['cells']}
    selected.update({r['name']: r['original'] for r in replication['copies']})
    instance = {n: dict(instance=r['instance'], stage=i) for r in binding['instances'] for i, n in enumerate(r['stages'])}
    cfg = json.loads((ROOT / 'phys/gf180-ws-1x1/block-timing.json').read_text())
    lib = ROOT / cfg['liberty']; assert sha(lib) == cfg['sha256'] == receipt['liberty_sha256']
    library = dict(groups(lib.read_text(), 'cell'))
    used = {c['type'] for c in cells.values()}
    state = {typ: model(body) for typ, body in library.items() if typ in used and list(groups(body, 'ff'))}
    drivers = {}; loads = defaultdict(list)
    for name, cell in cells.items():
        for pin, bits in cell['connections'].items():
            for bit in bits:
                if cell['port_directions'][pin] == 'output':
                    assert bit not in drivers; drivers[bit] = (name, pin)
                else: loads[bit].append(name + '/' + pin)
    def origin(bit):
        chain = []; seen = set()
        while bit in drivers:
            assert bit not in seen; seen.add(bit)
            name, pin = drivers[bit]; cell = cells[name]
            if not re.fullmatch(r'gf180mcu_fd_sc_mcu7t5v0__buf_(1|2|4|8|16)', cell['type']): break
            assert pin == 'Z' and set(cell['connections']) == {'I', 'Z'}
            chain.append(name); bit = cell['connections']['I'][0]
        return bit, drivers.get(bit), chain
    def clock(name):
        c = cells[name]['connections']; pin = 'CLK' if 'CLK' in c else 'CLKN'
        expr = re.sub(r'[()\s]', '', state[cells[name]['type']][0]['clocked_on'])
        assert expr in (pin, '!' + pin)
        return dict(pin=prefix + name + '/' + pin, domain=domains[name + '/' + pin], bit=c[pin][0],
                    positive_edge=expr == pin)
    rows = {}; origins = Counter(); buffers = set(); sequential = Counter()
    for name, cell in cells.items():
        if cell['type'] not in state: continue
        assert physical[prefix + name]['type'] == cell['type']
        ff, _ = state[cell['type']]; sequential['all'] += 1
        has_async = False
        for kind in ('clear', 'preset'):
            if kind not in ff: continue
            expr = re.sub(r'[()\s]', '', ff[kind]); assert re.fullmatch(r'!?\w+', expr)
            pin = expr.lstrip('!'); active = int(not expr.startswith('!')); has_async = True
            bit = cell['connections'][pin][0]; source, driver, chain = origin(bit)
            buffers.update(chain); origins[str(source)] += 1
            row = dict(cell=prefix + name, type=cell['type'], pin=pin, kind=kind, active_level=active,
                       clock=clock(name), origin=driver, origin_bit=source, buffers=chain,
                       classification='unclassified', basis='No exception or acceptance inferred')
            if name in selected and pin == 'RN':
                row.update(classification='C', basis='Source-bound added release pipeline; qualified parent RN',
                           source_binding=instance[selected[name]])
            elif driver and driver[0] in selected and driver[1] == 'Q':
                launch = clock(driver[0]); row['launch_clock'] = launch
                classification = release_class(launch, row['clock'], active)
                if classification == 'C':
                    row.update(classification='C', basis='Buffer-only active-low release from source-bound pipeline on the identical clock net and edge',
                               source_binding=instance[selected[driver[0]]],
                               identical_clock_net=True)
                elif classification == 'D':
                    row.update(classification='D', basis='Direct release crossing from distribution state to another domain')
                else:
                    row['basis'] = 'Clock net/edge or reset polarity needs a separate compatibility witness'
            if isinstance(source, str): row['constant_origin'] = source
            rows[prefix + name + '/' + pin] = row
        sequential['async' if has_async else 'non_async'] += 1
    handoffs = {}
    if a.main_handoff:
        def scalar(alias):
            value, = module['netnames'][alias]['bits']
            return value
        ungated = scalar('_clocks_ungatedClock')
        gate = cells['clocks.executor.gate.cell_0.cell_0']
        assert gate['type'] == 'gf180mcu_fd_sc_mcu7t5v0__icgtp_1'
        assert gate['connections']['CLK'] == [ungated] and gate['connections']['TE'] == ['0']
        gated, = gate['connections']['Q']
        for cohort, parent_alias, owners in [
            ('cold', '_resetDomains_released_coldMain', {'digital.subsystem.debugMainUp_coldMainConsumerRelease'}),
            ('warm', 'resetDomains._released_warmMain_r_released', {
                'digital.distributedMain_mainConsumerRelease', 'digital.subsystem.mainUp_mainConsumerRelease'})]:
            parent, parent_driver, _ = origin(scalar(parent_alias))
            output, driver, _ = origin(scalar('_resetDomains_released_'+cohort+'MainHandoff'))
            assert driver and parent_driver and driver[1] == parent_driver[1] == 'Q'
            hand, root = driver[0], parent_driver[0]
            hrow = rows[prefix+hand+'/RN']
            assert hrow['origin_bit'] == parent and hrow['origin'] == parent_driver
            assert hrow['active_level'] == 0 and cells[hand]['connections']['D'] == ['1']
            assert clock(root)['bit'] == ungated and clock(root)['positive_edge']
            assert clock(hand)['bit'] == ungated and not clock(hand)['positive_edge']
            logical = [i for i in binding['instances'] if i['instance'] in owners]
            assert {i['instance'] for i in logical} == owners
            stages = {n for i in logical for n in i['stages']}
            sinks = {prefix+n+'/RN' for n, original in selected.items() if original in stages}
            frontier = [output]
            visited = set()
            actual = set()
            while frontier:
                bit = frontier.pop()
                assert bit not in visited
                visited.add(bit)
                for load in loads[bit]:
                    name, pin = load.rsplit('/', 1)
                    cell = cells[name]
                    if pin == 'I' and re.fullmatch(r'gf180mcu_fd_sc_mcu7t5v0__buf_(1|2|4|8|16)', cell['type']):
                        frontier.append(cell['connections']['Z'][0])
                    else:
                        actual.add(prefix + load)
            assert not any(visited.intersection(port['bits']) for port in module['ports'].values()
                           if port['direction'] != 'input'), 'Exposed handoff net'
            args = [clock(root), clock(hand), cells[hand]['connections']['D'], hrow['origin_bit'], parent, actual, sinks]
            check_handoff(*args)
            for index, bad in [(1, dict(clock(hand), positive_edge=True)), (3,-1),
                               (5, actual - {min(actual)}), (5, actual | {'gate/E'})]:
                mutation = list(args)
                mutation[index] = bad
                try: check_handoff(*mutation)
                except ValueError: pass
                else: raise AssertionError('Handoff guard accepted injected fault')
            for pin in sinks:
                row = rows[pin]
                assert row['classification'] == 'C' and row['clock']['bit'] == gated
                assert row['clock']['positive_edge'] and row['active_level'] == 0
                row.update(launch_clock=clock(hand), handoff=cohort)
            hrow.update(classification='C', basis='Rising main root to falling main handoff',
                        launch_clock=clock(root), handoff=cohort)
            handoffs[cohort] = dict(root=prefix+root+'/Q', handoff=prefix+hand, sinks=sorted(sinks))
    witness = next(r for r in rows.values() if r.get('identical_clock_net'))
    launch = witness['launch_clock']; capture = witness['clock']
    assert release_class(launch, dict(capture, bit=-1), 0) == 'unclassified'
    assert release_class(launch, dict(capture, positive_edge=not capture['positive_edge']), 0) == 'unclassified'
    assert release_class(launch, capture, 1) == 'unclassified'
    assert release_class(launch, dict(capture, domain='fault-domain'), 0) == 'D'
    files = [Path(__file__), lib, base / 'result.json', base / 'canonical.json', base / 'distribution-binding.json',
             base / 'replication.json', chip / 'result.json', chip / 'physical.json',
             ROOT / 'hw/top/reference/measurements/plan04_screen.py', ROOT / 'tools/physical/scan_cells.py']
    assert all(sha(q) == h for q, h in evidence.items()), 'Source evidence changed during classification'
    result = dict(status='diagnostic_partial_classification', rows=rows, sequential=dict(sequential),
                  classes=dict(Counter(r['classification'] for r in rows.values())),
                  reset_buffers=len(buffers), largest_collapsed_origins=origins.most_common(20), main_handoffs=handoffs,
                  seconds=time.monotonic() - start, input_sha256={str(q.relative_to(ROOT)): sha(q) for q in files},
                  production_evidence_sha256=evidence,
                  collector_controls=['different-clock-net', 'opposite-clock-edge', 'active-high-control', 'cross-domain-release'],
                  scope='All standard-cell asynchronous pins; conservative C subset only. Constants and unclassified pins retained. No B exception or full audit acceptance.')
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: result[k] for k in ('status', 'sequential', 'classes', 'reset_buffers', 'seconds')}))


if __name__ == '__main__': main()
