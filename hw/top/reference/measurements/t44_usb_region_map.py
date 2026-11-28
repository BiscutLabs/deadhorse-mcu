"""Create the USB reset-only regional derivative of the recorded T44 production mapping."""
import argparse
from collections import defaultdict
import copy
import csv
from functools import lru_cache
import hashlib
import json
import re
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from tools.physical.reset_distribute import validate_distribution, YOSYS_SHA256
from tools.timing.usb_async import logic_functions
from tools.timing.usb_boundary import groups as liberty_groups
from t44_usb_region_check import ASYNC, BOUND, GATES, family, index, require, scalar, validate

BASE = ROOT / 'build/t44/handoff-distributed01'
GEOM = ROOT / 'build/t44/usb-geometry02'
BSTRUCT = ROOT / 'build/t44/class-b-structure01/result.json'
ORIGINAL_ODB = ROOT / 'build/t44/local-clock-trial02/chip_top.odb'
# Geometry and ancestry are for one source-mapped parent. A later production
# snapshot needs its own independently authenticated geometry and qualifications.
FIXED = {
    BASE/'result.json': 'efd4671f0eabb617981e83b4cee439764dee49be5efae13fa7f1d6853916ea8f',
    BSTRUCT: '608a7d9644b443328c6decb8530d177d8556496991acb5be53223579d6e3ba43',
    ORIGINAL_ODB: 'd9ec8ac75adde07a016b284b67c4698ab77753f9aeb991e589361673f7b73584',
    GEOM/'instances.tsv': '56ed14a4bb93ed8fdd8308a13a02ea3b423a278db5ab12d9c938417295974a71',
}
USB = 'digital.subsystem.usb.'
CHIP = 'i_chip_core.soc.'
ROLES = {USB+'appUp_appConsumerRelease':82, USB+'engine.engineReset_engineConsumerRelease':371}


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def load(p):
    return json.loads(p.read_text())


def dump(p,data):
    p.write_text(json.dumps(data, indent=2)+'\n')


def groups(sinks, pairs, coords):
    coupled = {p:tuple(sorted(pair)) for pair in pairs for p in pair}
    units = sorted({coupled.get(p,(p,)) for p in sinks})
    require({p for unit in units for p in unit}==sinks, 'Incomplete synchronizer pair')
    def partition(parts):
        flat = [pin for unit in parts for pin in unit]
        if len(flat)<=BOUND:
            return [sorted(flat)]
        span = [max(coords[n][i] for n,p in flat)-min(coords[n][i] for n,p in flat) for i in (0,1)]
        axis = int(span[1]>span[0])
        ordered = sorted(parts,key=lambda u:(sum(coords[n][axis] for n,p in u)/len(u),u))
        count = 0
        for cut,unit in enumerate(ordered[:-1],start=1):
            count += len(unit)
            if 2*count>=len(flat):
                break
        return partition(ordered[:cut])+partition(ordered[cut:])
    return partition(units)


def build(module, receipt, binding, struct, coords):
    cells = module['cells']
    # Original cells are immutable. Copy a touched cell before changing a pin.
    changed = {**module, 'cells':dict(cells)}
    dest = changed['cells']
    drive, loads = index(cells)
    used = set(drive) | set(loads)
    for table in ('ports','netnames'):
        used.update(b for rec in module[table].values() for b in rec['bits'])
    last = max(b for b in used if type(b) is int)
    pairs = {frozenset((r[s].removeprefix(CHIP),'RN') for s in ('first','second'))
             for r in struct['pairs'].values()}
    origins, rows = {}, []
    def clone(n,origin, inputs, outpin):
        nonlocal last
        require(n not in dest and n not in module['netnames'], 'Region name conflict')
        last += 1
        cloned = copy.deepcopy(cells[origin])
        cloned['connections'].update(inputs)
        cloned['connections'][outpin] = [last]
        dest[n] = cloned
        origins[n] = origin
        return last
    selected = {r['instance']:r for r in binding['instances'] if r['instance'].startswith(USB)}
    require(selected.keys()==ROLES.keys(), 'Unrecognized source release stages')
    for role,r in selected.items():
        first,src = r['stages']
        latch=cells[src]
        require(family(latch)=='dffrnq' and scalar(latch,'CLK')==r['clock'] and
                scalar(latch,'D')==scalar(cells[first],'Q'), 'Stage identity or clock mismatch')
        q = scalar(latch,'Q')
        sinks,seen,todo=set(),{q},[q]
        while todo:
            for n,p in loads[todo.pop()]:
                c=cells[n]
                if {'CLK','CLKN'} & c['connections'].keys():
                    if p in ASYNC:
                        sinks.add((n,p))
                    continue
                require(family(c) in GATES,'Unexpected release path at '+n)
                op, = [k for k,d in c['port_directions'].items() if d=='output']
                bit = scalar(c,op)
                if bit not in seen:
                    seen.add(bit)
                    todo.append(bit)
        require(len(sinks)==ROLES[role] and all(n in coords for n,p in sinks),'Unexpected physical sink inventory')
        for i,group in enumerate(groups(sinks,pairs,coords)):
            leaf=src if i==0 else src+f'_region_{i}'
            new_q=q if i==0 else clone(leaf,src,{},'Q')
            gates={}
            @lru_cache(None)
            def rebuild(bit):
                if bit==q:
                    return new_q
                if bit not in seen:
                    return bit
                n,op=drive[bit]
                c=cells[n]
                if family(c)=='buf':
                    return rebuild(scalar(c,'I'))
                name=leaf+'_gate_'+n.removeprefix(USB)
                pins={p:[rebuild(scalar(c,p))] for p,d in c['port_directions'].items() if d=='input'}
                gates[name]=n
                return clone(name,n,pins,op)
            if i:
                for n,p in group:
                    dest[n]=copy.deepcopy(dest[n])
                    dest[n]['connections'][p]=[rebuild(scalar(cells[n],p))]
            rows.append(dict(role=role,source=src,leaf=leaf,physical_leaf=CHIP+leaf,index=i,
                        sinks=group,physical_sinks=[CHIP+n+'/'+p for n,p in group],
                        added_gates=gates,physical_added_gates=[CHIP+n for n in sorted(gates)],
                        centroid_um=[sum(coords[n][j] for n,p in group)/len(group) for j in (0,1)],
                        bounds_um=[f(coords[n][j] for n,p in group) for f in (min,max) for j in (0,1)]))
    return changed, rows, origins, pairs


def fault_controls(parent,changed,rows,origins,pairs,funcs):
    cells = changed['cells']
    def reject(name, alterations, reason):
        altered={**changed,'cells':dict(cells)}
        for (n,p),bits in alterations.items():
            cell=copy.deepcopy(altered['cells'][n])
            cell['connections'][p]=bits
            altered['cells'][n]=cell
        try:
            validate(parent,altered,rows,origins,pairs,funcs)
        except ValueError as ex:
            require(reason in str(ex), name+' failed for unrelated reason: '+str(ex))
            return str(ex)
        raise ValueError('Fault was accepted: '+name)
    leaf = next(g for g in rows if g['index']==1)
    opposite = next(g for g in rows if g['role']!=leaf['role'])
    gate = next(n for g in rows for n in g['added_gates'] if family(cells[n]) in {'and2','nand2','nor2'})
    # Mutate a gate's side input to a literal, leaving its connection to the
    # correct release leaf intact. Sink-count validation alone cannot catch it.
    original = cells[origins[gate]]
    pin = next(p for p,d in original['port_directions'].items() if d=='input' and
               original['connections'][p]==cells[gate]['connections'][p])
    return dict(
        miswire=reject('miswire',{(gate,pin):['1']},'Changed pin function'),
        foreign_clock=reject('clock',{(leaf['leaf'],'CLK'):cells[opposite['leaf']]['connections']['CLK']},'Foreign D, clock'),
        hidden_excess=reject('excess',{(n,p):parent['cells'][n]['connections'][p] for n,p in leaf['sinks']},'Hidden excess'))


def check_hashes(table):
    for p,h in table.items():
        require(digest(p)==h, 'Changed dependency: '+str(p))


def run(output):
    started=time.monotonic()
    out=output.resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(exist_ok=False,parents=True)
    check_hashes(FIXED)
    r=load(BASE/'result.json')
    validate_distribution(BASE)
    lib=ROOT/load(ROOT/'phys/gf180-ws-1x1/block-timing.json')['liberty']
    exe=Path(shutil.which('yosys') or '/missing-yosys').resolve()
    lock=ROOT/'tools/env/lock.json'
    require(digest(lib)==r['liberty_sha256'] and digest(exe)==YOSYS_SHA256 and
            lock.read_bytes()==Path('/opt/deadhorse-env/lock.json').read_bytes(),'Wrong Liberty/tool environment')
    funcs=logic_functions(lib)
    geom=load(GEOM/'result.json')
    require(geom['odb']==FIXED[ORIGINAL_ODB] and geom['tsv_sha256']==FIXED[GEOM/'instances.tsv'] and
            geom['dbu_per_um']==2000,'Wrong geometry')
    aliases=r['replica_renames']
    require(aliases=={USB+f'usb_enable_replica_{i}':f'usb_enable_replica_{i}' for i in range(3)},'Wrong cadence aliases')
    data=load(BASE/'mapped.json')
    top=data['modules']['DeadhorseSoc']
    coords,masters={},{}
    with (GEOM/'instances.tsv').open() as f:
        for row in csv.DictReader(f,delimiter='\t'):
            n=aliases.get(row['name'],row['name'])
            require(n not in coords,'Duplicate placement name')
            coords[n]=[(int(row[a+'min'])+int(row[a+'max']))/(2*geom['dbu_per_um']) for a in 'xy']
            masters[n]=row['type']
    candidate,rows,origins,pairs=build(top,r,load(BASE/'distribution-binding.json'),load(BSTRUCT),coords)
    sink_names={n for g in rows for n,p in g['sinks']}
    resized={n:(top['cells'][n]['type'],masters[n]) for n in sink_names if masters[n]!=top['cells'][n]['type']}
    needed={typ for variants in resized.values() for typ in variants}
    signatures={}
    for typ,body in liberty_groups(lib.read_text(),'cell'):
        if typ in needed:
            ff, = liberty_groups(body,'ff')
            outputs={pin:re.search(r'\bfunction\s*:\s*"([^"]+)"',s)[1] for pin,s in liberty_groups(body,'pin')
                     if re.search(r'\bfunction\s*:',s)}
            signatures[typ]=(ff,outputs)
    for n,(mapped,placed) in resized.items():
        require(mapped.rsplit('_',1)[0]==placed.rsplit('_',1)[0] and signatures[mapped]==signatures[placed],
                'Endpoint storage function changed in geometry: '+n)
    checks=validate(top,candidate,rows,origins,pairs,funcs)
    faults=fault_controls(top,candidate,rows,origins,pairs,funcs)
    data['modules']['DeadhorseSoc']=candidate
    (out/'mapped.json').write_text(json.dumps(data))
    script=out/'export.ys'
    script.write_text('\n'.join([f'read_json {out}/mapped.json','check -assert','scc -expect 0',
        f'tee -o {out}/area.txt stat -liberty {lib}',f'write_json {out}/canonical.json',
        f'write_verilog -noattr -noexpr {out}/mapped.v'])+'\n')
    with (out/'export.log').open('w') as log:
        subprocess.run([str(exe),'-Q','-T','-s',str(script)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
    for name in ('analog-sockets.json','sram-instances.json'):
        shutil.copyfile(BASE/name,out/name)
    island=load(BASE/'island-preservation.json')
    dump(out/'island-preservation.json', dict(status='pass',reference_sha256=island['reference_sha256'],
        certificate_sha256=island['certificate_sha256'],parent_island_sha256=digest(BASE/'island-preservation.json'),
        projected_map_sha256=digest(out/'canonical.json'),
        scope='All parent functional pins identical. Changed RN/SETN pins project through the same source FF and Liberty functions. New FFs remain full-rate; no timing exception or physical pulse qualification is inherited.'))
    sources={str(p):h for p,h in FIXED.items()}
    for p in (lib,exe,lock,GEOM/'result.json',BASE/'mapped.json',BASE/'distribution-binding.json',
              Path(__file__),Path(__file__).with_name('t44_usb_region_check.py'),ROOT/'tools/timing/usb_async.py',
              ROOT/'tools/timing/usb_boundary.py',BASE/'island-preservation.json'):
        sources[str(p)]=digest(p)
    check_hashes(sources)
    dump(out/'regions.json',dict(groups=rows,origins=origins,replica_renames=aliases,physical_prefix=CHIP,
        resized_parent_flops=resized,geometry_odb=FIXED[ORIGINAL_ODB],geometry_tsv=FIXED[GEOM/'instances.tsv'],units='um',
        canonical_sha256=digest(out/'canonical.json'),physical_new_cells={CHIP+n:CHIP+origin for n,origin in origins.items()}))
    members=out/'usb-region-members.json'
    dump(members,dict(new_cells=sorted(origins),groups=[dict(release=g['leaf'],sinks=g['sinks']) for g in rows],
                      parent_region_odb_sha256=FIXED[ORIGINAL_ODB]))
    # Parent island equality applies to the original map. This derivative is
    # certified by the explicit region projection instead of that older claim.
    res={k:v for k,v in r.items() if k not in ('reset_distribution','checkpoint_sha256','projection','island_preservation')}
    res.update(mapped_sha256=digest(out/'canonical.json'),verilog_sha256=digest(out/'mapped.v'),usb_region_members_sha256=digest(members),
        checkpoint_sha256={p.name:digest(p) for p in out.iterdir() if p.is_file()},
        usb_regional_distribution=dict(parent_directory=str(BASE),parent_receipt_sha256=FIXED[BASE/'result.json'],
            input_sha256=sources,checks=checks,faults=faults,seconds=time.monotonic()-started,
            scope='Mapped digital functional projection only. Fresh placement, pulse/electrical and timing checks outstanding.'))
    dump(out/'result.json',res)
    print(json.dumps(dict(checks=checks,faults=faults,canonical=res['mapped_sha256'])),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    run(parser.parse_args().output)
