"""Check buffer-only class C sources and inject two actual OpenDB rewires in memory."""
import argparse
from collections import defaultdict
import csv
from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import odb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.physical.reset_class_b import sha
from tools.physical.reset_class_b_shadow import envelope, physical_source, selector, statements
from tools.physical.scan_cells import groups
from tools.physical.usb_cells import signature


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('binding','manifest','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--shadow',type=Path,required=True,help='Completed before/after STA replay directory')
    a=parser.parse_args()
    start=time.monotonic()
    out=a.output.resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(parents=True,exist_ok=False)
    binding=json.loads(a.binding.read_text())
    assert binding['status']=='verified physical class B topology'
    files=binding['input_sha256']
    assert all(sha(k)==v for k,v in files.items())
    (odbname,)=[p for p in files if p.endswith('.odb')]
    assert files[odbname]==binding['odb_sha256']
    manifest=json.loads(a.manifest.read_text())
    cert,=[Path(p) for p in files if p.endswith('result.json') and
           json.loads(Path(p).read_text()).get('status')=='structural class B']
    structural=json.loads(cert.read_text())
    assert structural['manifest_sha256']==sha(a.manifest)
    db=odb.dbDatabase.create()
    odb.read_db(db,odbname)
    block=db.getChip().getBlock()
    clocks=[]
    for name in files:
        if name.endswith('clocks.tsv'):
            with Path(name).open() as f:
                clocks.append({r['pin']:r['clock'] for r in csv.DictReader(f,delimiter='\t')})
    assert len(clocks)==4
    corners=[dict(groups(Path(p).read_text(),'cell')) for p in files
             if 'gf180mcu_fd_sc_mcu7t5v0__' in p and p.endswith('.lib')]
    assert len(corners)==2

    @lru_cache(None)
    def liberty(typ):
        ss,ff=(signature(c[typ]) for c in corners)
        assert ss==ff
        return ss

    @lru_cache(None)
    def origin(netname):
        net=block.findNet(netname)
        (driver,)=[t for t in net.getITerms() if str(t.getMTerm().getIoType())=='OUTPUT']
        inst=driver.getInst()
        pin=driver.getMTerm().getName()
        typ=inst.getMaster().getName()
        if re.fullmatch(r'gf180mcu_fd_sc_mcu7t5v0__(buf|clkbuf|inv|clkinv)_\d+',typ):
            expr=re.sub(r'[()\s]','',liberty(typ)['pins'][pin]['function'])
            assert expr in ('I','!I')
            name,parity=origin(inst.findITerm('I').getNet().getName())
            return name,parity^(expr=='!I')
        return inst.getName()+'/'+pin,False

    # Bind the first D as well as the Q-to-D peer checked in the ODB receipt.
    # Placement may duplicate tie cells and resize logic but cannot change
    # their functions. The two nonconstant permits are normalized to their
    # actual mapped, function-checked drivers.
    inventory_file,=[p for p,h in files.items() if h==structural['inventory_sha256']]
    (mapped_file,)=[p for p in json.loads(Path(inventory_file).read_text())['input_sha256']
                    if p.endswith('/canonical.json')]
    assert sha(mapped_file)==structural['inputs'][mapped_file]
    mapped=json.loads(Path(mapped_file).read_text())['modules']['DeadhorseSoc']['cells']
    driver_bits={bit:(n,pin) for n,c in mapped.items() for pin,bits in c['connections'].items()
                 if c['port_directions'][pin]=='output' for bit in bits}
    loads=defaultdict(list)
    for name,cell in mapped.items():
        for pin,bits in cell['connections'].items():
            if cell['port_directions'][pin]=='input':
                for bit in bits:
                    loads[bit].append((name,pin))

    @lru_cache(None)
    def mapped_loads(bit):
        sinks=set()
        for name,pin in loads[bit]:
            cell=mapped[name]
            if liberty(cell['type'])['ff']:
                sinks.add('i_chip_core.soc.'+name+'/'+pin)
            else:
                for p,bits in cell['connections'].items():
                    if cell['port_directions'][p]=='output':
                        for b in bits:
                            sinks.update(mapped_loads(b))
        return frozenset(sinks)

    @lru_cache(None)
    def physical_loads(name):
        net=block.findNet(name)
        assert not net.getBTerms(), 'Exposed first-stage state '+name
        sinks=set()
        for t in net.getITerms():
            if str(t.getMTerm().getIoType())!='INPUT':
                continue
            inst=t.getInst()
            if liberty(inst.getMaster().getName())['ff']:
                sinks.add(inst.getName()+'/'+t.getMTerm().getName())
            else:
                for o in inst.getITerms():
                    if str(o.getMTerm().getIoType())=='OUTPUT':
                        sinks.update(physical_loads(o.getNet().getName()))
        return frozenset(sinks)
    witnesses={}
    for pair in structural['pairs'].values():
        first=pair['first']
        if first in witnesses:
            continue
        for member in (first,pair['second']):
            inst=block.findInst(member)
            canonical_type=mapped[member.removeprefix('i_chip_core.soc.')]['type']
            assert liberty(inst.getMaster().getName())==liberty(canonical_type)
        first_cell=mapped[first.removeprefix('i_chip_core.soc.')]
        bit,=first_cell['connections']['D']
        driver,inv=origin(block.findInst(first).findITerm('D').getNet().getName())
        inst,pin=driver.rsplit('/',1)
        cell_type=block.findInst(inst).getMaster().getName()
        if pair['permit'] is None:
            const=liberty(cell_type)['pins'][pin]['function']
            assert bit=='1' and const in ('0','1') and bool(int(const))!=inv,(first,driver,const,inv)
        else:
            while isinstance(bit,int):
                name,output=driver_bits[bit]
                cell=mapped[name]
                if not re.fullmatch(r'gf180mcu_fd_sc_mcu7t5v0__buf_\d+',cell['type']):
                    break
                bit,=cell['connections']['I']
            assert not inv and driver=='i_chip_core.soc.'+name+'/'+output
            assert liberty(cell_type)==liberty(cell['type'])
        actual_loads=physical_loads(block.findInst(first).findITerm('Q').getNet().getName())
        assert actual_loads==mapped_loads(first_cell['connections']['Q'][0])
        assert pair['second']+'/D' in actual_loads
        if pair['permit']!='resetDomains.aon.permit':
            assert actual_loads=={pair['second']+'/D'}
        for load in actual_loads:
            name,sink_pin=load.rsplit('/',1)
            assert sink_pin=='D'
            inst=block.findInst(name)
            cp,=[name+'/'+p for p in ('CLK','CLKN') if inst.findITerm(p)]
            for table in clocks:
                assert table[cp]==table[first+'/'+pair['clock_pin']]
        witnesses[first]=dict(physical_driver=driver,inverted=inv,permit=pair['permit'],
                              first_Q_data_loads=sorted(actual_loads))

    def check(row):
        ff=block.findInst(row['cell'])
        expected='i_chip_core.soc.'+row['origin'][0]+'/'+row['origin'][1]
        name,complemented=origin(ff.findITerm(row['pin']).getNet().getName())
        root,pin=name.rsplit('/',1)
        source=block.findInst(root)
        if not liberty(source.getMaster().getName())['ff']:
            raise ValueError('combinational reset driver '+name)
        cp,=[root+'/'+p for p in ('CLK','CLKN') if source.findITerm(p)]
        if any(table[cp]!=table[row['clock']['pin']] for table in clocks):
            raise ValueError('cross-domain release '+name)
        if pin!='Q' or complemented or name!=expected:
            raise ValueError('wrong reset source '+name)

    rows=[row for row in manifest['rows'].values() if row['classification']=='C']
    for row in rows:
        check(row)
    row=next(r for r in rows if r.get('identical_clock_net') and r['clock']['domain']=='aon')
    sink=block.findInst(row['cell']).findITerm(row['pin'])
    foreign=next(r for r in rows if r.get('identical_clock_net') and r['clock']['domain']=='usb')
    reg=block.findInst('i_chip_core.soc.'+foreign['origin'][0]).findITerm('Q')
    original=sink.getNet()
    master=next(i.getMaster() for i in block.getInsts() if re.fullmatch(
        r'gf180mcu_fd_sc_mcu7t5v0__and2_\d+',i.getMaster().getName()))
    gate=odb.dbInst_create(block,master,'T44_FAULT_reset_gate')
    output=odb.dbNet_create(block,'T44_FAULT_gated_reset')
    pins=sorted((t for t in gate.getITerms() if str(t.getMTerm().getIoType())=='INPUT'),
                key=lambda t:t.getMTerm().getName())
    a_pin,b_pin=pins
    a_pin.connect(original)
    b_pin.connect(reg.getNet())
    gated,=[t for t in gate.getITerms() if str(t.getMTerm().getIoType())=='OUTPUT']
    gated.connect(output)
    defects=[]
    for fault,driver in [('cross-domain release',reg),('combinational reset driver',gated)]:
        assert driver.getNet()!=original
        sink.disconnect()
        sink.connect(driver.getNet())
        try:
            check(row)
        except ValueError as e:
            assert str(e).startswith(fault+' '), str(e)
            defects.append(dict(sink=row['cell']+'/'+row['pin'],driver=str(e),fault=fault))
        else:
            raise ValueError('Injected reset fault escaped')
        finally:
            sink.disconnect()
            sink.connect(original)
        check(row)
    # Execute an additional narrow but forbidden exception on this real, timed
    # ordinary C endpoint in a separate process. Verify its physical effect
    # and require the same serialized-envelope checker to reject the result.
    shadow=json.loads((a.shadow/'result.json').read_text())
    assert shadow['status']=='pass scoped class B shadow replay'
    assert shadow['inputs'][str(a.binding.resolve())]==sha(a.binding)
    helpers={str(p):sha(p) for p in (ROOT/'tools/physical'/name for name in (
             'reset_class_b.py','reset_class_b_odb.py','reset_class_b_shadow.py','scan_cells.py','usb_cells.py'))}
    assert helpers[str(ROOT/'tools/physical/reset_class_b.py')]==structural['inputs'][str(ROOT/'tools/physical/reset_class_b.py')]
    assert helpers[str(ROOT/'tools/physical/reset_class_b_odb.py')]==files[str(ROOT/'tools/physical/reset_class_b_odb.py')]
    assert helpers[str(ROOT/'tools/physical/reset_class_b_shadow.py')]==shadow['runner']
    inventory=json.loads(Path(inventory_file).read_text())['pairs']
    roles=('recovery','removal')
    unmodeled=sorted([physical_source(p['start']),p['end'],role] for p in inventory
                     if p['start']=='analog_por_supplyReset_n' for role in roles)
    timeable=sum(p['start'] not in ('analog_por_supplyReset_n','porBypass') for p in binding['pairs'])
    events=sum(p['category']=='functional-event' for p in inventory)
    straps=sum(p['start']=='porBypass' for p in inventory)
    assert set(shadow['results'])=={'ss-rc','ss-external','ff-rc','ff-external'}
    for stats in shadow['results'].values():
        assert stats['missing_before']==unmodeled and stats['timeable']==timeable
        assert stats['excluded_checks']==2*timeable and stats['timed_events']==2*events
        assert stats['retained_static_strap_checks']==2*straps
    scope=(a.shadow/'ss-rc').resolve()
    def read_artifact(path):
        key=str(path.relative_to(a.shadow.resolve()))
        assert sha(path)==shadow['artifacts'][key],key
        return path.read_text()
    marker='estimate_parasitics -placement\n'
    original_script=read_artifact(scope/'before/shadow.tcl')
    assert original_script.count(marker)==1
    setup=original_script.partition(marker)[0].replace(str(scope/'before'),str(out))+marker
    intended=read_artifact(scope/'after/class-b.sdc')
    base=read_artifact(scope/'before/effective.sdc')
    launch=row['launch_clock']['pin']
    q='i_chip_core.soc.'+'/'.join(row['origin'])
    end=row['cell']+'/'+row['pin']
    extra=f'set_false_path -from {selector(launch)} -through {selector(q)} -rise_to {selector(end)}'
    script=out/'ordinary-excluded.tcl'
    command=shadow['results']['ss-rc']['runs']['before']['command']
    script.write_text(setup+intended+f'''
proc ordinary_checks {{expected}} {{
  foreach delay {{max_rise min_rise}} role {{recovery removal}} {{
    set paths [find_timing_paths -from {selector(q)} -to {selector(end)} -path_delay $delay]
    if {{[llength $paths] != $expected}} {{error "Ordinary $role count"}}
    if {{$expected && [[lindex $paths 0] check_role] ne $role}} {{error "Ordinary check role"}}
  }}
}}
ordinary_checks 1
{extra}
ordinary_checks 0
write_sdc {{{out}/fault.sdc}}
puts T44_ORDINARY_FAULT_EXECUTED
''')
    cmd=[*command[:-1],str(script)]
    log=out/'sta.log'
    with log.open('w') as f:
        subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,check=True)
    assert 'T44_ORDINARY_FAULT_EXECUTED' in log.read_text().splitlines()
    approved=statements(intended.replace('chip_pins','get_pins'))
    executed=(out/'fault.sdc').read_text()
    # Demonstrate exact representability of this one extra arc, then show
    # omission from the independently bound synchronizer allowlist fails.
    envelope(base,executed,approved+[extra.replace('chip_pins','get_pins')])
    try:
        envelope(base,executed,approved)
    except ValueError as e:
        assert str(e)=='Executed source-to-pin false path envelope differs', str(e)
    else:
        raise ValueError('Executed exception on ordinary pin accepted')
    defects.append(dict(fault='ordinary class C exclusion',sink=end,driver=q,command=cmd,checks_suppressed=2))
    assert sha(odbname)==binding['odb_sha256']
    (out/'result.json').write_text(json.dumps(dict(status='pass',checked=len(rows),faults=defects,
        first_stage_data=witnesses,
        seconds=time.monotonic()-start,odb=binding['odb_sha256'],manifest=sha(a.manifest),
        binding=sha(a.binding),shadow=sha(a.shadow/'result.json'),runner=sha(__file__),
        helpers=helpers,command=sys.argv),indent=2)+'\n')
    print(f'{len(rows)} direct class C pins; {len(defects)} physical mutations detected')


if __name__=='__main__':
    main()
