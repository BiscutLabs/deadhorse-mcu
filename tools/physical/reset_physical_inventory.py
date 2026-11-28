"""Measure reset fanout/buffers and flop inventory directly from an ODB.

This is an inventory, not logical equivalence or timing acceptance. Reset net
tracing collapses only library buffer cells; it never collapses reset logic.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import odb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.physical.scan_cells import groups, model
from tools.physical.usb_cells import signature


def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--state', required=True); p.add_argument('--output', required=True)
    a = p.parse_args(); started = time.monotonic()
    state = (ROOT / a.state).resolve(); out = (ROOT / a.output).resolve()
    out.relative_to(ROOT / 'build'); out.mkdir(parents=True, exist_ok=False)
    odbfile = Path(json.loads(state.read_text())['odb'])
    lock = ROOT / 'phys/gf180-ws-1x1/pdk-lock.json'; locked = json.loads(lock.read_text())
    lib = ROOT / 'build/t43/pdk-candidate/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__ss_125C_3v00.lib'
    assert sha(lib) == locked['files'][lib.name]
    executable = Path('/proc/self/exe').resolve()
    wrapper = Path('/nix/store/bccb19a0l8q7g83kdgbabr8fh6j2gf74-openroad-2026-02-17/bin/openroad')
    assert sha(wrapper) == 'a58debef32b592a7f2622a42a65434c313f2d332b84dc15af4798b33db24e0b4'
    assert executable == wrapper.with_name('.openroad-wrapped') and str(executable).encode() in wrapper.read_bytes()
    assert sha(executable) == '455d13846ab841554d6dbb130f4d62cdbb15d5ef02a4e71013d7ef2a3cf9e33c', 'Use pinned native OpenROAD'
    assert odb.__file__ == 'odb_py.py', 'Unexpected external OpenDB Python binding'
    inputs = {str(q): sha(q) for q in (Path(__file__).resolve(), ROOT / 'tools/physical/scan_cells.py',
              ROOT / 'tools/physical/usb_cells.py', ROOT / 'tools/timing/usb_boundary.py',
              executable, wrapper, state, odbfile, lock, lib)}
    db = odb.dbDatabase.create(); odb.read_db(db, str(odbfile)); block = db.getChip().getBlock()
    used = {i.getMaster().getName() for i in block.getInsts()}
    library = dict(groups(lib.read_text(), 'cell'))
    models = {t: model(b)[0] for t, b in library.items() if t in used and list(groups(b, 'ff'))}
    buffers = {t for t in used if re.fullmatch(r'gf180mcu_fd_sc_mcu7t5v0__(?:buf|clkbuf|dlya|dlyb|dlyc)_\d+', t)}
    for typ in buffers:
        spec = signature(library[typ])
        assert spec['ff'] == [] and set(spec['pins']) == {'I', 'Z'}, ('Unqualified buffer pins/state', typ)
        assert spec['pins']['I']['direction'] == 'input' and spec['pins']['Z']['direction'] == 'output'
        assert re.sub(r'[()\s]', '', spec['pins']['Z']['function']) == 'I', ('Non-buffer function', typ)
    drivers = {}; fanout = {}
    for net in block.getNets():
        if str(net.getSigType()) in ('POWER', 'GROUND'): continue
        output = [t for t in net.getITerms() if str(t.getMTerm().getIoType()) == 'OUTPUT']
        assert len(output) <= 1, 'Multiple reset/data drivers'
        drivers[net.getName()] = output[0] if output else None
        fanout[net.getName()] = sum(str(t.getMTerm().getIoType()) == 'INPUT' for t in net.getITerms())
    def origin(net):
        chain = []; seen = set()
        while (driver := drivers.get(net.getName())) is not None:
            assert net.getName() not in seen; seen.add(net.getName())
            inst = driver.getInst(); typ = inst.getMaster().getName()
            if typ not in buffers: break
            assert driver.getMTerm().getName() == 'Z'
            chain.append(inst.getName()); net = inst.findITerm('I').getNet(); assert net
        driver = drivers.get(net.getName())
        return net.getName(), (driver.getInst().getName() + '/' + driver.getMTerm().getName()) if driver else None, chain
    counts = Counter(); reset_buffers = set(); reset_nets = set(); roots = Counter(); pins = []
    units = block.getDbUnitsPerMicron(); logic_area = 0
    for inst in block.getInsts():
        typ = inst.getMaster().getName(); master = inst.getMaster()
        if typ.startswith('gf180mcu_fd_sc_mcu7t5v0__') and not typ.endswith(('__filltie', '__endcap')) and not re.fullmatch(r'.*__(?:fill|fillcap)_\d+', typ):
            logic_area += master.getWidth() * master.getHeight() / units ** 2
        if typ not in models: continue
        ff = models[typ]; controls = [k for k in ('clear', 'preset') if k in ff]
        counts['all'] += 1; counts['async' if controls else 'non_async'] += 1
        for kind in controls:
            expr = re.sub(r'[()\s]', '', ff[kind]); assert re.fullmatch(r'!?\w+', expr)
            pin = inst.findITerm(expr.lstrip('!')); assert pin and pin.getNet()
            net = pin.getNet(); source, driver, chain = origin(net)
            roots[(source, driver)] += 1; reset_buffers.update(chain); reset_nets.add(net.getName())
            for name in chain:
                b = block.findInst(name)
                reset_nets.update(b.findITerm(p).getNet().getName() for p in ('I', 'Z'))
            pins.append(dict(pin=inst.getName() + '/' + pin.getMTerm().getName(), type=typ, kind=kind,
                             active_level=int(not expr.startswith('!')), net=net.getName(), root=source, driver=driver, buffers=chain))
    result = dict(status='measured_inventory', seconds=time.monotonic() - started, sequential=dict(counts),
                  reset_buffers=len(reset_buffers), reset_nets=len(reset_nets), logic_area_mm2=logic_area / 1e6,
                  reset_buffer_types=dict(Counter(block.findInst(n).getMaster().getName() for n in reset_buffers)),
                  buffer_types=sorted(buffers), command=dict(executable=str(executable), mode='-python -exit', argv=sys.argv),
                  odb_binding='odb_py.py embedded in the authenticated OpenROAD executable',
                  delay_cells=dict(Counter(i.getMaster().getName() for i in block.getInsts() if re.fullmatch(r'.*__(?:dlya|dlyb|dlyc)_\d+', i.getMaster().getName()))),
                  largest_reset_nets=sorted([(n, fanout[n]) for n in reset_nets], key=lambda r: r[1], reverse=True)[:20],
                  collapsed_origins=[dict(net=k[0], driver=k[1], sinks=v) for k, v in roots.most_common()],
                  input_sha256=inputs, scope='Physical standard-cell FF and reset-buffer/net counts; excludes macro internals. No class, timing, electrical or function acceptance.')
    (out / 'pins.json').write_text(json.dumps(pins, indent=2))
    result['artifact_sha256'] = {'pins.json': sha(out / 'pins.json')}
    assert all(sha(p) == h for p, h in inputs.items())
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: result[k] for k in ('status', 'seconds', 'sequential', 'reset_buffers', 'logic_area_mm2')}))


if __name__ == '__main__': main()
