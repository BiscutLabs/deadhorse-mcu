"""Place the source mux and two receivers on a copy of the T44 compact CTS state."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

import odb
import openroad

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from clock_source_projection import projection
BASELINE = '8af521956e95eef25eac6db7222b85012357da638cb4354f2c7c234d49ade874'
RAILS = {'VDD': 'VDD', 'DVDD': 'VDD', 'VNW': 'VDD', 'VSS': 'VSS', 'DVSS': 'VSS', 'VPW': 'VSS'}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def pins(inst):
    return {p.getMTerm().getName(): p.getNet().getName() if p.getNet() else None for p in inst.getITerms()}


def frozen(block, excluded):
    h = hashlib.sha256()
    for i in sorted(block.getInsts(), key=lambda i: i.getName()):
        if i.getName() not in excluded:
            row = [i.getName(), i.getMaster().getName(), i.getOrigin(), i.getOrient(), i.getPlacementStatus(), pins(i)]
            h.update(json.dumps(row, sort_keys=True).encode() + b'\n')
    return h.hexdigest()


def edge_geometry(master, name):
    edges = set()
    for p in master.findMTerm(name).getMPins():
        for b in p.getGeometry():
            for x in (0, master.getWidth()):
                if x in (b.xMin(), b.xMax()):
                    edges.add((x, b.getTechLayer().getName(), b.yMin(), b.yMax()))
    if not edges:
        raise ValueError('No abutment rail geometry for ' + name)
    return edges


def box(shape):
    return shape.xMin(), shape.yMin(), shape.xMax(), shape.yMax()


def place_new(block, additions):
    """Pick row sites clear of all existing cells, fences and blockages."""
    occupied = [box(i.getBBox()) for i in block.getInsts() if i.getName() not in additions]
    occupied.extend(box(b.getBBox()) for b in block.getBlockages())
    occupied.extend(box(b) for r in block.getRegions() for b in r.getBoundaries())
    for name, (inst, target) in additions.items():
        width, height = inst.getMaster().getWidth(), inst.getMaster().getHeight()
        rows = sorted(block.getRows(), key=lambda r: abs(r.getOrigin()[1] - target[1]))
        best = None
        for row in rows:
            left, y = row.getOrigin()
            if best and abs(y-target[1]) > best[0]:
                break
            if row.getSite().getHeight() != height:
                continue
            pitch = row.getSpacing()
            right = left + row.getSiteCount() * pitch
            intervals = sorted((max(left, x0), min(right, x1)) for x0, y0, x1, y1 in occupied
                               if y0 < y+height and y1 > y and x0 < right and x1 > left)
            last = left
            for x0, x1 in [*intervals, (right, right)]:
                low = (last-left+pitch-1)//pitch
                high = (x0-width-left)//pitch
                if low <= high:
                    x = left + pitch * min(high, max(low, round((target[0]-left)/pitch)))
                    distance = abs(x-target[0]) + abs(y-target[1])
                    if best is None or distance < best[0]:
                        best = distance, x, y, row.getOrient()
                last = max(last, x1)
        if best is None:
            raise ValueError('No legal spare site for ' + name)
        _, x, y, orient = best
        inst.setOrient(orient)
        inst.setLocation(x, y)
        inst.setPlacementStatus('PLACED')
        occupied.append(box(inst.getBBox()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('state', 'projection', 'parent', 'candidate', 'chip', 'output'):
        p.add_argument('--'+name, required=True, type=Path)
    p.add_argument('--absorb-root-buffer', action='store_true',
                   help='Replace the first non-inverting CTS buffer with the higher-drive mux')
    a = p.parse_args()
    a.output.resolve().relative_to(ROOT/'build')
    a.output.mkdir(parents=True, exist_ok=False)
    state = json.loads(a.state.read_bytes())
    old = Path(state['odb'])
    if digest(old) != BASELINE:
        raise ValueError('Requires the authenticated T44 compact CTS database')
    proof = json.loads(a.projection.read_bytes())
    if proof != projection(a.parent,a.candidate,a.chip):
        raise ValueError('Projection does not reproduce from candidate hierarchy and mapped chip')
    distributed = ROOT/'build/t44/handoff-distributed01/result.json'
    regional = ROOT/'build/t44/usb-regional-map03/result.json'
    if (json.loads(distributed.read_bytes())['reset_distribution']['parent_receipt_sha256'] != proof['parent_map_receipt_sha256']
            or json.loads(regional.read_bytes())['usb_regional_distribution']['parent_receipt_sha256'] != digest(distributed)):
        raise ValueError('Clock projection does not descend from the T44 logical parent')
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(old))
    block = design.getBlock()
    db = tech.getDB()
    clk = block.findInst('clk_pad')
    before_clk = pins(clk)
    output = clk.findITerm('Y').getNet()
    sinks = sorted((t.getInst().getName(), t.getMTerm().getName()) for t in output.getITerms()
                   if t.getInst().getName() != clk.getName())
    if sinks != [('clkbuf_0_i_chip_core.soc.oscIn', 'I')]:
        raise ValueError('Primary receiver is not the sole source of the preserved clock tree')
    pads = [block.findInst(f'analog\\[{n}\\].pad') for n in (0, 1)]
    excluded = {i.getName() for i in [clk, *pads]}
    first = block.findInst(sinks[0][0])
    target = first.getLocation()
    removed = {}
    def area_um2(master):
        return master.getWidth() * master.getHeight() / block.getDbUnitsPerMicron()**2
    removed_area = 0.0
    if a.absorb_root_buffer:
        if first.getMaster().getName() != 'gf180mcu_fd_sc_mcu7t5v0__clkbuf_16':
            raise ValueError('Unexpected CTS root buffer')
        removed[first.getName()] = pins(first)
        removed_area = area_um2(first.getMaster())
        excluded.add(first.getName())
    witness = frozen(block, excluded)
    before_count = len(block.getInsts())
    additions = {}
    def new(name, kind, target):
        if block.findInst(name):
            raise ValueError('ECO instance name collision: ' + name)
        inst = odb.dbInst.create(block, db.findMaster(kind), name)
        for term in inst.getITerms():
            supply = RAILS.get(term.getMTerm().getName())
            if supply:
                term.connect(block.findNet(supply))
        additions[name] = inst, target
        return inst
    def wire(name):
        if block.findNet(name):
            raise ValueError('ECO net name collision: ' + name)
        return odb.dbNet.create(block, name)
    if a.absorb_root_buffer:
        old_root = output
        output = first.findITerm('Z').getNet()
        sinks = sorted((t.getInst().getName(),t.getMTerm().getName()) for t in output.getITerms()
                       if t.getInst().getName()!=first.getName())
        if sinks != [(f'clkbuf_1_{n}_0_i_chip_core.soc.oscIn','I') for n in (0,1)]:
            raise ValueError('Unexpected child CTS branch')
        odb.dbInst.destroy(first)
    mux_type = proof['mux'].removesuffix('_1') + '_4' if a.absorb_root_buffer else proof['mux']
    if a.absorb_root_buffer:
        sys.path.insert(0,str(ROOT/'tools/timing'))
        from usb_boundary import groups
        cfg = json.loads((ROOT/'phys/gf180-ws-1x1/block-timing.json').read_bytes())
        lib = ROOT/'build/t43/pdk-candidate/gf180mcuD/libs.ref'/cfg['library']/'lib'/Path(cfg['liberty']).name
        if digest(lib) != cfg['sha256']:
            raise ValueError('Mux Liberty differs from mapping library')
        cells = dict(groups(lib.read_text(),'cell'))
        def logic(kind, pin):
            return re.findall(r'\bfunction\s*:\s*"([^"]+)"',dict(groups(cells[kind],'pin'))[pin])
        if logic(mux_type,'Z') != logic(proof['mux'],'Z') or len(logic(mux_type,'Z')) != 1:
            raise ValueError('Higher-drive mux changes the logical function')
        if logic('gf180mcu_fd_sc_mcu7t5v0__clkbuf_16','Z') != ['I']:
            raise ValueError('CTS root is not a non-inverting buffer')
    source = new('t45_source_mux', mux_type, target)
    primary = wire('t45_primary')
    clk.findITerm('Y').connect(primary)
    if a.absorb_root_buffer:
        if old_root.getITerms() or old_root.getBTerms():
            raise ValueError('Disconnected upstream CTS net still has terminals')
        odb.dbNet.destroy(old_root)
    source.findITerm('I0').connect(primary)
    source.findITerm('Z').connect(output)
    placed = []
    for idx, (oldpad, pin) in enumerate(zip(pads, ('I1','S'))):
        spec = proof['pads'][pin]
        old_master = oldpad.getMaster()
        new_master = db.findMaster(spec['cell'])
        oldpins = pins(oldpad)
        origin, orient, status = oldpad.getOrigin(), oldpad.getOrient(), oldpad.getPlacementStatus()
        oldbox = box(oldpad.getBBox())
        pad_name = oldpad.getName()
        if old_master.getName() != 'gf180mcu_fd_io__asig_5p0' or oldpins['ASIG5V'] != spec['port']:
            raise ValueError('Unexpected north bond pad')
        for rail in ('VDD','DVDD','VSS','DVSS'):
            if oldpins[rail] != RAILS[rail] or edge_geometry(old_master, rail) != edge_geometry(new_master, rail):
                raise ValueError('Changed pad supply or rail abutment: ' + rail)
        term = block.findBTerm(spec['port'])
        if not term or term.getNet().getName() != spec['port']:
            raise ValueError('North bond port is disconnected')
        odb.dbInst.destroy(oldpad)
        pad = odb.dbInst.create(block, new_master, pad_name)
        pad.setOrient(orient)
        pad.setOrigin(*origin)
        pad.setPlacementStatus(status)
        if box(pad.getBBox()) != oldbox:
            raise ValueError('North site moved')
        pad.findITerm('PAD').connect(term.getNet())
        for rail in ('VDD','DVDD','VSS','DVSS'):
            pad.findITerm(rail).connect(block.findNet(oldpins[rail]))
        signal = wire('t45_backup' if idx == 0 else 't45_select')
        pad.findITerm('Y').connect(signal)
        source.findITerm(pin).connect(signal)
        for pull in ('PU','PD'):
            name = 't45_tiel_' + str(idx) + '_' + pull
            tie = new(name, 'gf180mcu_fd_sc_mcu7t5v0__tiel', pad.getLocation())
            zero = wire(name + '_n')
            tie.findITerm('ZN').connect(zero)
            pad.findITerm(pull).connect(zero)
        placed.append(dict(name=pad_name, receiver=spec['cell'], origin=origin, orient=orient, nets=pins(pad)))
    place_new(block, additions)
    if before_count+len(additions)-len(removed) != len(block.getInsts()) or frozen(block, excluded | additions.keys()) != witness:
        raise ValueError('An existing instance, pin, supply or placement changed')
    if pins(clk) != dict(before_clk, Y='t45_primary'):
        raise ValueError('Unexpected primary receiver change')
    if pins(source) != dict(I0='t45_primary', I1='t45_backup', S='t45_select', Z=output.getName(),
                            VDD='VDD', VNW='VDD', VPW='VSS', VSS='VSS'):
        raise ValueError('Mux connectivity differs from freshly mapped candidate')
    if sorted((t.getInst().getName(), t.getMTerm().getName()) for t in output.getITerms()) != sorted([*sinks,('t45_source_mux','Z')]):
        raise ValueError('ECO changed a CTS sink')
    design.evalTclString('check_placement -verbose')
    odb_path = (a.output/'chip_top.odb').resolve()
    design.writeDb(str(odb_path))
    (a.output/'state.json').write_text(json.dumps({'odb':str(odb_path), 'metrics':{}}, indent=2)+'\n')
    added_area = sum(area_um2(i.getMaster()) for i,_ in additions.values())
    receipt = dict(parent_odb_sha256=BASELINE, odb_sha256=digest(odb_path), source_projection_sha256=digest(a.projection),
                   parent_regional_map_sha256=digest(regional), parent_non_eco_instance_pin_placement_sha256=witness,
                   compact_parent_instances=before_count, pads=placed, retained_tree_sink=sinks, mux=pins(source),
                   footprint_um2=dict(standard_cells_added=added_area,standard_cells_removed=removed_area,
                                      standard_cell_delta=added_area-removed_area,pad_delta=0),
                   removed_root_buffer=removed,
                   inserted={k:dict(master=i.getMaster().getName(), xy=i.getLocation()) for k,(i,_) in additions.items()},
                   scope=('Placed source ECO with the original first CTS buffer absorbed into the mux. Both child branches, all leaves and functional data paths are preserved.'
                          if removed else 'Placed source ECO on original CTS geometry with the original clock tree and data graph.'))
    (a.output/'result.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print('PASS compact CTS ECO: original graph and sites preserved; new cells legally placed')


if __name__ == '__main__':
    main()
