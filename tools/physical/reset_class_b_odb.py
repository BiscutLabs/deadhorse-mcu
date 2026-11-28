"""Bind T44 release pairs and source cones to the actual post-CTS OpenDB."""
import argparse
from collections import defaultdict
import csv
from functools import lru_cache
import json
from pathlib import Path
import re
import sys
import time

import odb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.physical.reset_class_b import sha
from tools.physical.scan_cells import groups
from tools.physical.usb_cells import signature


def physical_source(name):
    pads = {'externalReset_n': 'rst_n_PAD', 'pins_usbVbus': 'input_PAD[11]',
            'porBypass': 'input_PAD[2]', 'analog_por_supplyReset_n': 'i_chip_core.soc.por/supplyReset_n'}
    if name in pads:
        return pads[name]
    if name.startswith('i_chip_core.soc.'):
        return name
    gpio = re.fullmatch(r'pins_(aonExtraIn|inactive_gpioIn)\[([0-2])\]', name)
    if gpio:
        return f'bidir_PAD[{int(gpio[2]) + (37 if gpio[1] == "aonExtraIn" else 1)}]'
    raise ValueError('Unknown mapped source '+name)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('certificate', 'inventory', 'screen', 'output'):
        p.add_argument('--'+name, required=True, type=Path)
    a = p.parse_args()
    start = time.monotonic()
    out = a.output.resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(exist_ok=False,parents=True)
    files = {}

    def read(path, expected=None):
        path = path.resolve()
        digest = sha(path)
        assert expected is None or digest == expected, path
        files[str(path)] = digest
        return path.read_text()

    cert = json.loads(read(a.certificate))
    inv = json.loads(read(a.inventory, cert['inventory_sha256']))
    assert cert['status'] == 'structural class B'
    assert cert['contributions'] == [r for r in inv['pairs'] if r['category'] in ('foreign','input')]
    ends = set(cert['pairs'])
    by_end = defaultdict(set)
    for row in inv['pairs']:
        by_end[row['end']].add(physical_source(row['start']))
    clock_tables = {}
    libs = {}
    odbs = set()
    for corner in ('ss','ff'):
        audit_dir = a.screen/('clock-'+corner)
        audit = json.loads(read(audit_dir/'result.json'))
        assert audit['status'] == 'pass'
        odbs.update((name,digest) for name,digest in audit['input_sha256'].items() if name.endswith('.odb'))
        reset = json.loads(read(a.screen/('reset-'+corner)/'result.json'))
        assert reset['status'] == 'measured_raw_not_qualified'
        assert cert['manifest_sha256'] in reset['input_sha256'].values()
        for mode in ('rc','external'):
            def artifact(name):
                key = mode+'/'+name
                return read(audit_dir/key, audit['artifact_sha256'][key])
            clock_tables[corner+'/'+mode] = {r['pin']:r['clock'] for r in csv.DictReader(
                artifact('clocks.tsv').splitlines(),delimiter='\t')}
            (lib,) = [Path(s) for s in artifact('libraries.txt').splitlines() if 'gf180mcu_fd_sc_mcu7t5v0__' in s]
            if corner not in libs:
                text = read(lib,reset['input_sha256'][str(lib)])
                libs[corner] = dict(groups(text, 'cell'))
    (odbname, odbhash), = odbs
    files[odbname] = sha(odbname)
    assert files[odbname] == odbhash
    db = odb.dbDatabase.create()
    odb.read_db(db,odbname)
    block = db.getChip().getBlock()
    expected_clock = {r['end']:r['clock'] for r in inv['pairs']}
    pad_cells = {'gf180mcu_fd_io__in_s','gf180mcu_fd_io__in_c','gf180mcu_fd_io__bi_24t'}

    @lru_cache(None)
    def driver(netname):
        net = block.findNet(netname)
        drivers = [t for t in net.getITerms() if str(t.getMTerm().getIoType()) == 'OUTPUT']
        (t,) = drivers
        return t

    @lru_cache(None)
    def function(typ):
        a, b = (signature(libs[c][typ]) for c in ('ss','ff'))
        assert a == b, typ
        return a

    @lru_cache(None)
    def origins(netname):
        net = block.findNet(netname)
        if net.getBTerms():
            term, = net.getBTerms()
            return frozenset({term.getName().replace('\\','')})
        t = driver(netname)
        inst, pin = t.getInst(), t.getMTerm().getName()
        typ = inst.getMaster().getName()
        if typ in pad_cells:
            assert pin == 'Y', (inst.getName(),pin)
            return origins(inst.findITerm('PAD').getNet().getName())
        source = inst.getName()+'/'+pin
        if typ == 'PorBrownoutMacro':
            assert source == physical_source('analog_por_supplyReset_n')
            return frozenset({source})
        model = function(typ)
        if model['ff']:
            return frozenset({source})
        assert typ.startswith('gf180mcu_fd_sc_mcu7t5v0__') and not list(groups(libs['ss'][typ],'latch')), typ
        terms = [j for j in inst.getITerms() if str(j.getMTerm().getIoType()) == 'INPUT'
                 and str(j.getMTerm().getSigType()) not in ('POWER','GROUND')]
        return frozenset().union(*(origins(j.getNet().getName()) for j in terms))

    def identity(net):
        parity = False
        seen = set()
        while True:
            assert net.getName() not in seen
            seen.add(net.getName())
            t = driver(net.getName())
            inst = t.getInst()
            pin = t.getMTerm().getName()
            typ = inst.getMaster().getName()
            if not re.fullmatch(r'gf180mcu_fd_sc_mcu7t5v0__(buf|clkbuf|inv|clkinv)_\d+',typ):
                return inst.getName()+'/'+pin,parity
            expression = re.sub(r'[()\s]','',function(typ)['pins'][pin]['function'])
            assert expression in ('I','!I')
            parity ^= expression == '!I'
            net = inst.findITerm('I').getNet()

    pairs = []
    for pin, stages in cert['pairs'].items():
        first = block.findInst(stages['first'])
        second = block.findInst(stages['second'])
        assert identity(second.findITerm('D').getNet()) == (first.getName()+'/Q',False)
        assert identity(first.findITerm('RN').getNet()) == identity(second.findITerm('RN').getNet())
        for inst in (first,second):
            clock = inst.getName()+'/'+stages['clock_pin']
            assert all(table[clock] == expected_clock[pin] for table in clock_tables.values())
        sink, port = pin.rsplit('/',1)
        actual = origins(block.findInst(sink).findITerm(port).getNet().getName())
        assert actual == by_end[pin], (pin,sorted(actual ^ by_end[pin]))
    for row in inv['pairs']:
        if row['category'] not in ('foreign','input'):
            continue
        entry = dict(row,physical=physical_source(row['start']))
        if row['category']=='foreign':
            inst, qpin = entry['physical'].rsplit('/',1)
            flop = block.findInst(inst)
            assert qpin == 'Q' and function(flop.getMaster().getName())['ff']
            cp, = [inst+'/'+name for name in ('CLK','CLKN') if flop.findITerm(name)]
            assert all(table[cp] == row['source_domain'] != row['clock'] for table in clock_tables.values())
            entry['launch_clock_pin'] = cp
        pairs.append(entry)
    assert all(sha(path)==h for path,h in files.items())
    files[str(Path(__file__).resolve())] = sha(__file__)
    result = dict(status='verified physical class B topology', pairs=pairs,
                  input_sha256=files, odb_sha256=odbhash, seconds=time.monotonic()-start)
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(f'{len(ends)} release pins; {len(pairs)} physical contributions')


if __name__=='__main__':
    main()
