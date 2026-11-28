"""Assemble the placed design's pre-CTS parent without invoking synthesis or P&R."""
import argparse
import copy
import csv
import hashlib
import json
from pathlib import Path
import sys
from collections import defaultdict

ROOT = next(p for p in Path(__file__).resolve().parents if (p/'hw/top/reference/soc.yaml').is_file())
sys.path.insert(0, str(ROOT / 'tools/physical'))

BASE = ROOT / 'build/t44/usb-regional-chip01'
NEW = ROOT / 'build/t45/physical-map01'
T44 = ROOT / 'build/t44/regional-flow02'
T45 = ROOT / 'build/t45'
PADS = ['clk_pad', 'analog[0].pad', 'analog[1].pad']
WIRES = ['p06_primary', 'p06_backup', 'p06_select']
MUX = 't45_source_mux'


def load(path):
    return json.loads(path.read_bytes())


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, separators=(',', ':')) + '\n', newline='\n')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def native(path):
    return '/work/' + path.relative_to(ROOT).as_posix()


def graph(out, name, reference):
    design = load(BASE / name)
    module = design['modules']['chip_top']
    before = module['cells']
    newer = load(NEW / name)['modules']['chip_top']
    require(module['ports'] == newer['ports'], 'Top-level port drift')
    oldclock, = before[PADS[0]]['connections']['Y']
    pins = {pin: newer['cells'][pad]['connections']['Y'] for pin, pad in zip(('I0','I1','S'), PADS)}
    source, = [c for c in newer['cells'].values() if all(c['connections'].get(p) == v for p,v in pins.items())]
    require(source['type'] == reference['mux'], 'Wrong mux master')
    highest = max(b for net in module['netnames'].values() for b in net['bits'] if isinstance(b, int))
    fresh = [highest + i for i in (1, 2, 3)]
    require(not any(b in fresh for c in before.values() for pins in c['connections'].values() for b in pins), 'Net ID collision')
    require(MUX not in before and not set(WIRES) & module['netnames'].keys(), 'Name collision')
    # Change only two master views, the driver of the primary receiver and the three mux inputs.
    for i, pad in enumerate(PADS):
        orig = before[pad]['connections']
        cell = copy.deepcopy(newer['cells'][pad])
        pin = 'PAD' if i == 0 else 'ASIG5V'
        require(orig[pin] == cell['connections']['PAD'] and all(orig[p]==cell['connections'][p] for p in ('DVDD','DVSS','VDD','VSS')), 'Package/supply mismatch')
        cell['connections']['Y'] = [fresh[i]]
        before[pad] = cell
        module['netnames'][WIRES[i]] = dict(hide_name=0, bits=[fresh[i]], attributes={})
    mux = copy.deepcopy(source)
    mux['connections'] = dict(zip(('I0','I1','S','Z'), ([x] for x in [*fresh, oldclock])))
    before[MUX] = mux
    save(out / name, design)
    return module


def verilog(out):
    text = (BASE / 'chip_top.v').read_text()
    add = '  gf180mcu_fd_sc_mcu7t5v0__mux2_1 t45_source_mux (.I0(p06_primary), .I1(p06_backup), .S(p06_select), .Z(\\i_chip_core.soc.oscIn ));'
    def once(old, new):
        nonlocal text
        require(text.count(old) == 1, 'Missing or ambiguous original text: ' + old)
        text = text.replace(old,new)
    once('  wire _0000_;', '  wire p06_primary, p06_backup, p06_select;\n  wire _0000_;')
    once('    .Y(\\i_chip_core.soc.oscIn )\n  );', '    .Y(p06_primary)\n  );')
    for i, master in enumerate(('in_s','in_c')):
        old = f'  gf180mcu_fd_io__asig_5p0 \\analog[{i}].pad  (\n    .ASIG5V(analog_PAD[{i}]),'
        new = f'  gf180mcu_fd_io__{master} \\analog[{i}].pad  (\n    .PAD(analog_PAD[{i}]),\n    .Y({WIRES[i+1]}),\n    .PU(1\'h0),\n    .PD(1\'h0),'
        once(old, new)
    once('endmodule', add + '\nendmodule')
    (out/'chip_top.v').write_text(text, newline='\n')


def reset_inventory(out, manifest):
    partitions=defaultdict(list)
    with manifest.open() as f:
        for row in csv.DictReader(f,delimiter='\t'):
            start,end=row['start'],row['end']
            if row['category']=='C':
                group='usb_C' if '.subsystem.usb.' in start+end else 'nonusb_C'
            elif row['category']=='B':
                if start=='i_chip_core.soc.por/supplyReset_n':continue
                group='raw_B'
            else:
                require(row['category']=='GPIO event','New reset class')
                group='gpio_event'
            require(not any(c in start+end for c in '{}\n\t'),'Unsafe mapped identifier')
            partitions[group].append((start,end))
    pairs={k:set(v) for k,v in partitions.items()}
    require(all(len(pairs[k])==len(v) for k,v in partitions.items()),'Duplicate reset classification')
    bist_sources=['i_chip_core.soc._235019_/Q','i_chip_core.soc._235021_/Q']
    bist_sinks=['i_chip_core.soc._218983_/RN','i_chip_core.soc._218986_/RN']
    for i,s in enumerate(bist_sources):
        require(all((s,e) in pairs['nonusb_C'] for e in bist_sinks),'BIST transfer identity changed')
        partitions['bist_source_'+str(i)]=[(s,e) for e in bist_sinks]
    with (out/'reset-classes.tsv').open('w',newline='\n') as f:
        f.write('class\tstart\tend\n')
        for group,rows in partitions.items():
            for s,d in sorted(rows):f.write(f'{group}\t{s}\t{d}\n')


def main():
    from strap_boundary import audit, source_module, write_modes
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(parents=True, exist_ok=False)
    frozen = {BASE/'result.json':'f7cc0d7f5cc652d8bc4e277606f67177b194c205d6d77fb261939478137ea572',
              NEW/'result.json':'386b46abe9755bbe1977a6f3c0598d5fad91fea7393173d7952d8b7863db8dec',
              T45/'projection02/result.json':'7259352ec7dca9dbba29c08409e760e9fb3357dcf11b592b1857bc049b42cd13',
              T45/'compact-short-root03/result.json':'2bba8fc5860f80b0c3f7883cec908006c5d5c5559106f0d7004a6796f8dbffcd',
              T44/'result.json':'ca94ebb09a4779e2f6d1ab056451b5e04adb4fbe22367211fdc06016e09ae1d9'}
    for p,h in list(frozen.items()):
        require(sha(p)==h,'Changed archived producer '+str(p))
    projection = load(T45/'projection02/result.json')
    for d, files in [(BASE,['mapped.json','physical.json','chip_top.v']),(NEW,['mapped.json','physical.json']),
                     (T44,['config.json','rc.sdc','external.sdc','expected-clocks.json'])]:
        for n in files:
            h=load(d/'result.json')['artifact_sha256'][n]
            require(sha(d/n)==h, 'Changed input '+str(d/n))
            frozen[d/n]=h
    require(projection['candidate_chip_sha256'] == sha(NEW/'mapped.json'), 'Wrong mapped projection')
    require(sha(ROOT/'build/t44/handoff01/map/result.json') == projection['parent_map_receipt_sha256'], 'Wrong T44 projection')
    regional=ROOT/'build/t44/usb-regional-map03/result.json'
    distributed=ROOT/'build/t44/handoff-distributed01/result.json'
    require(load(BASE/'result.json')['input_sha256'][regional.relative_to(ROOT).as_posix()] == sha(regional)
            and load(regional)['usb_regional_distribution']['parent_receipt_sha256']==sha(distributed)
            and load(distributed)['reset_distribution']['parent_receipt_sha256']==projection['parent_map_receipt_sha256'], 'Broken distributed parent chain')
    hybrid = graph(out, 'mapped.json', projection)
    del hybrid
    physical = graph(out, 'physical.json', projection)
    del physical
    verilog(out)
    # BOOT_MODE is also GPIO1. Rebind the branch to actual sampled origin on the hybrid map.
    branches = audit(load(out/'mapped.json')['modules']['chip_top'])
    parent = load(ROOT/'build/plan06/strap-modes01/result.json')
    require(parent['status']=='pass' and parent['map_sha256']==projection['candidate_chip_sha256'], 'Unmatched strap audit')
    for sig in branches:
        roles=lambda branch: sorted((source_module(e),e['pin']) for e in branch['ends'].values() if e['pin']!='CLK')
        require(roles(branches[sig])==roles(parent['results'][sig]),'Changed non-clock strap destination '+sig)
    boot, = [p for p,e in branches['BOOT_MODE']['ends'].items() if source_module(e)=='BootModeStrap']
    pin_manifest=ROOT/'build/t44/compact-diagnostics01/measured-join/release-contributions.tsv'
    require(sha(pin_manifest)=='ee2fbdbc46ee95da5c1c7fd256131cfa01e65a89d11152663fa1aadd145f3d63','Changed T44 pin inventory')
    with pin_manifest.open() as f:
        pins=[r['end'] for r in csv.DictReader(f,delimiter='\t') if r['start']=='i_chip_core.soc.por/supplyReset_n' and r['category']=='B']
    require(len(set(pins))==len(pins)==32 and set(pins)=={n for n,r in branches['POR_BYPASS']['ends'].items() if r['pin']=='RN'},'Unexpected asynchronous POR endpoints')
    frozen[pin_manifest]=sha(pin_manifest)
    reset_inventory(out,pin_manifest)
    modes=out/'modes';modes.mkdir()
    overlays=write_modes(modes,branches,boot)
    for key, row in overlays.items():
        hf, aon = key.split('-')[:2]
        d=T45/f'{hf}-short-ss02/constraints'
        base=d/(aon+'.sdc'); h=load(d/'result.json')['artifact_sha256'][base.name]
        require(sha(base)==h and load(d/'result.json')['parent_receipt_sha256']==sha(T44/'result.json'), 'Wrong compact SDC')
        frozen[base]=h
        p=modes/row['sdc']
        p.write_text(base.read_text()+p.read_text(), newline='\n')
        row['sha256']=sha(p)
    cfg=load(T44/'config.json')
    mode=native(modes/'primary-rc-normal-por-normal-boot.sdc')
    cfg.update(PNR_SDC_FILE=mode, SIGNOFF_SDC_FILE=mode, FALLBACK_SDC=mode, GRT_ALLOW_CONGESTION=False,
               RUN_POST_CTS_RESIZER_TIMING=True, RUN_DRT=True, RUN_SPEF_EXTRACTION=True, RUN_MCSTA=True,
               RUN_MAGIC_DRC=True,RUN_KLAYOUT_DRC=True,RUN_LVS=True,RUN_MAGIC_STREAMOUT=True,
               RUN_KLAYOUT_STREAMOUT=True,RUN_ANTENNA_REPAIR=True)
    save(out/'config.json',cfg)
    save(out/'initial-state.json',dict(nl=native(out/'chip_top.v'), json_h=native(out/'mapped.json'),metrics={}))
    result=dict(status='prepared_not_run',requires=['Round 1 frozen-source design regression gate','independent netlist transport and region review'],
                footprint_parent=sha(BASE/'physical.json'),source_projection=projection,
                boot_sample=boot,por_endpoints=sorted(pins), strap_first_state_counts={s:r['pin_counts'] for s,r in branches.items()},modes=overlays,
                inputs={k.relative_to(ROOT).as_posix():v for k,v in frozen.items()},
                artifacts={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()})
    save(out/'prepared.json',result)
    print('Prepared distributed pre-layout clock splice and',len(overlays),'mode SDCs:',out)


if __name__=='__main__':
    main()
