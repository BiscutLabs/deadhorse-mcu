"""Trace regional USB assertion paths from physical pins and their original producers.

With --mapped-only, derive and test the source inventory without loading an ODB
or running STA. --odb accepts only a database bound by the supplied screen.
"""
import argparse
from collections import Counter
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT))
from tools.timing.usb_boundary import groups

CHIP='i_chip_core.soc.'
USB=CHIP+'digital.subsystem.usb.'
CHIP_JSON='99ad7b4be73a30ab275f64296628a7c6db2b1bc5c8b250c23ceee3abaab091cc'
MAP_RECEIPT='fbc4afc9932e6d8b781769f728d23f924f7ae100c268505c6b8aea14e5f615b2'
LIB_PREFIX='gf180mcu_fd_sc_mcu7t5v0__'
ALIASES={'_7496_':'engine._sie_bus_reset_o','_7537_':'engine._control_sessionFlush',
         '_6492_':'engine._control_outToggleReset[1]','_7134_':'engine._control_inToggleReset[1]',
         '_7539_':'_engine_configured','_7381_':'_engine_txReset','_7619_':'_engine_rxReset',
         '_7637_':'_engine_sessionReset','_7655_':'_usbUp_r_released','_7609_':'_appRoot_r_released',
         '_7205_':'engine._release_released'}
ANCHORS={k:USB+k+'/Q' for k in ALIASES}
REF=ROOT/'build/t44/usb-map03'
MAP=ROOT/'build/t44/usb-regional-map03'
CHIPDIR=ROOT/'build/t44/usb-regional-chip01'


def must(value,reason):
    if not value:
        raise ValueError(reason)


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def read(p):
    return json.loads(p.read_text())


def spec():
    mapping=read(MAP/'result.json')
    must(sha(MAP/'result.json')==MAP_RECEIPT and sha(CHIPDIR/'physical.json')==CHIP_JSON,'Wrong regional map')
    region=read(MAP/'regions.json')
    must(sha(MAP/'regions.json')==mapping['checkpoint_sha256']['regions.json'],'Wrong region inventory')
    island=read(MAP/'island-preservation.json')
    must(sha(REF/'mapped.json')==island['reference_sha256'] and
         sha(REF/'certificate/result.json')==island['certificate_sha256'],'Wrong USB sources')
    m=read(REF/'mapped.json')['modules']['Usb']
    for root,alias in ALIASES.items():
        value,index=(alias[:-3],1) if alias.endswith('[1]') else (alias,0)
        must(m['cells'][root]['connections']['Q']==[m['netnames'][value]['bits'][index]],'Incorrect producer '+root)
    pairs={}
    producers={v:ALIASES[k] for k,v in ANCHORS.items()}
    cone_sinks=set()
    leaves=set()
    for group in region['groups']:
        leaf=group['physical_leaf']
        leaves.add(leaf)
        key=leaf+'/Q'
        producers[key]=group['role']
        pins=set(group['physical_sinks'])
        must(not pins & cone_sinks,'Duplicate regional sink')
        cone_sinks.update(pins)
        pairs[key]=pins
    # The same local engine reset can asynchronously withdraw an active bus,
    # flush or toggle cause. Trace each victim's clear pin as well as each leaf.
    victims=[USB+n+'/RN' for n in ('_7496_','_7537_','_6492_','_7134_')]
    guards={name+'/RN' for name in leaves}
    return producers,cone_sinks|guards|set(victims),pairs,victims


class Mapped:
    def __init__(self):
        cells=read(CHIPDIR/'physical.json')['modules']['chip_top']['cells']
        self.cells=cells
        self.outputs={bit:n+'/'+p for n,c in cells.items() for p,d in c['port_directions'].items()
                      if d=='output' for bit in c['connections'][p]}
    def master(self,name):
        return self.cells[name]['type']
    def driver(self,pin):
        n,p=pin.rsplit('/',1)
        b,=self.cells[n]['connections'][p]
        return self.outputs[b]
    def inputs(self,n):
        return [n+'/'+p for p,d in self.cells[n]['port_directions'].items() if d=='input']


class Physical:
    def __init__(self,odb_path):
        import odb
        self.db=odb.dbDatabase.create()
        odb.read_db(self.db,str(odb_path))
        self.block=self.db.getChip().getBlock()
    def master(self,n):
        return self.block.findInst(n).getMaster().getName()
    def driver(self,pin):
        n,p=pin.rsplit('/',1)
        iterm=self.block.findInst(n).findITerm(p)
        net=iterm.getNet()
        must(not net.getBTerms(),'Unexpected port on regional cone at '+pin)
        out,=[t for t in net.getITerms() if t.getIoType()=='OUTPUT']
        return out.getInst().getName()+'/'+out.getMTerm().getName()
    def inputs(self,n):
        return [n+'/'+t.getMTerm().getName() for t in self.block.findInst(n).getITerms() if t.getIoType()=='INPUT']


def trace(graph, producers, targets, pairs):
    edge_types={}
    @lru_cache(None)
    def paths(pin):
        src=graph.driver(pin)
        edge_types[src,pin]='net'
        if src in producers:
            return ((src,pin),)
        n,p=src.rsplit('/',1)
        master=graph.master(n)
        must(re.fullmatch(LIB_PREFIX+r'(?:buf|clkbuf|clkinv|inv|and[234]|nand[234]|nor[234]|or[234])_\d+',master),
             'Unidentified regional cone producer: '+src+' '+master)
        result=[]
        for inp in graph.inputs(n):
            edge_types[inp,src]=master
            result.extend(path+(src,pin) for path in paths(inp))
        return tuple(result)
    incidence={pin:paths(pin) for pin in sorted(targets)}
    for key,expected in pairs.items():
        actual={p for p in set.union(*pairs.values()) if any(s[0]==key for s in incidence[p])}
        must(actual==expected,'Regional physical owner mismatch: '+key)
    reachable={p[0] for items in incidence.values() for p in items}
    must(reachable==producers.keys(),'Producer inventory mismatch')
    return incidence,edge_types


def lib_limits(path,masters):
    source=path.read_text()
    must(re.search(r'time_unit\s*:\s*"?1ns"?\s*;',source),'Wrong time unit')
    found={}
    for cell,body in groups(source,'cell'):
        if cell not in masters:
            continue
        for pin,data in groups(body,'pin'):
            if pin not in ('RN','SETN'):
                continue
            scalar=float(re.search(r'\bmin_pulse_width_low\s*:\s*([\d.]+)',data)[1])
            max_slew=float(re.search(r'\bmax_transition\s*:\s*([\d.]+)',data)[1])
            conditions={}
            for _,timing in groups(data,'timing'):
                if not re.search(r'timing_type\s*:\s*min_pulse_width\s*;',timing):
                    continue
                must(re.search(r'related_pin\s*:\s*"'+pin+r'"',timing),'Unexpected pulse clock')
                (kind,table),=groups(timing,'fall_constraint')
                must(kind=='scalar' and not list(groups(timing,'rise_constraint')),'Unsupported constraint table')
                when=re.search(r'when\s*:\s*"([^"]+)"',timing)[1]
                must(when not in conditions,'Duplicate pulse condition')
                conditions[when]=float(re.search(r'values\s*\(\s*"([\d.]+)"\s*\)',table)[1])
            must(set(conditions)=={'!CLK&!D','!CLK&D','CLK&!D','CLK&D'},'Missing pulse conditions')
            found[cell,pin]=dict(scalar_ns=scalar,when_ns=conditions,minimum_low_ns=max(scalar,*conditions.values()),
                                 max_transition_ns=max_slew)
    must({m for m,p in found}==masters,'Missing receiver Liberty cell')
    return {m+'/'+p:v for (m,p),v in found.items()}


def tcl(prelude, edges, out):
    # Query actual arc delay, including reset-to-Q arcs. Arrival times at
    # unrelated clock edges cannot be subtracted to obtain this transfer.
    header="""
sta::find_delays
set corner [sta::cmd_corner]
set tab [open {%s} w]
puts $tab "from\tto\tedge_from\tedge_to\tearly_ns\tlate_ns"
set electrical [open {%s} w]
puts $electrical "pin\trise_early_ns\trise_late_ns\tfall_early_ns\tfall_late_ns\tmin_cap_pf\tmax_cap_pf"
proc exact {name} {
  set p [sta::find_pin $name]
  if {$p eq "NULL" || [get_full_name $p] ne $name} {error "unbound pin $name"}
  return $p
}
proc observe {name} {
  global electrical corner
  set p [exact $name]
  set vertices [$p vertices]
  if {[llength $vertices] != 1} {error "ambiguous vertex $name"}
  set v [lindex $vertices 0]
  set fields [list $name]
  foreach rf {rise fall} {
    foreach mm {min max} {lappend fields [sta::format_time [$v slew_corner $rf $corner $mm] 9]}
  }
  set n [$p net]
  foreach mm {min max} {lappend fields [sta::format_capacitance [$n capacitance $corner $mm] 9]}
  puts $electrical [join $fields "\t"]
}
proc transfer {f t} {
  global tab corner
  set count 0
  foreach edge [get_timing_edges -from [exact $f] -to [exact $t]] {
    foreach arc [$edge timing_arcs] {
      set early [$edge arc_delay $arc $corner min]
      set late [$edge arc_delay $arc $corner max]
      puts $tab [join [list $f $t [$arc from_edge_name] [$arc to_edge_name] [sta::format_time $early 9] [sta::format_time $late 9]] "\t"]
      incr count
    }
  }
  if {!$count} {error "missing physical timing arc $f -> $t"}
}
""" % (out/'arcs.tsv',out/'slew-load.tsv')
    pins=sorted({p for edge in edges for p in edge})
    return prelude+header+'\n'+'\n'.join('observe {'+p+'}' for p in pins)+'\n'+'\n'.join(
        'transfer {'+a+'} {'+b+'}' for a,b in sorted(edges))+'\nclose $tab\nclose $electrical\nputs T44_USB_PULSE_ARCS_COMPLETE\n'


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--screen',type=Path,help='Qualified regional reset screen directory (actual ODB)')
    p.add_argument('--mode',choices=['rc','external'])
    p.add_argument('--output',required=True,type=Path)
    args=p.parse_args()
    out=args.output.resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(exist_ok=False,parents=True)
    producers,targets,pairs,victims=spec()
    if args.screen:
        must(args.mode,'Missing AON mode')
        screen=args.screen.resolve()
        receipt=read(screen/'result.json')
        inputs=receipt['input_sha256']
        must(receipt['status']=='measured_raw_not_qualified' and
             receipt['corner'] in ('max_ss_125C_3v00','min_ff_n40C_3v60'),'Wrong corner or incomplete screen')
        ob,=[Path(n) for n in inputs if n.endswith('.odb')]
        must(sha(ob)==inputs[str(ob)] and CHIP_JSON in inputs.values(),'Fresh ODB and chip binding missing')
        graph=Physical(ob)
    else:
        graph=Mapped()
    paths,edges=trace(graph,producers,targets,pairs)
    for pin in victims:
        edges[pin,pin.rsplit('/',1)[0]+'/Q']='async-clear'
    for src in pairs:
        edges[src.rsplit('/',1)[0]+'/RN',src]='async-clear'
    masters={n:graph.master(n.rsplit('/',1)[0]) for n in targets}
    libs=ROOT/'build/t43/pdk-candidate/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib'
    limits={}
    hashes={}
    for corner in ('ss_125C_3v00','ff_n40C_3v60'):
        lib=libs/(LIB_PREFIX+corner+'.lib')
        limits[corner]=lib_limits(lib,set(masters.values()))
        hashes[str(lib)]=sha(lib)
    result=dict(scope='physical topology and measurement input' if args.screen else 'mapped source topology and Liberty only',
        producers=producers,targets=masters,members={s:sorted(v) for s,v in pairs.items()},victims=victims,
        paths=paths,edges=[[a,b,k] for (a,b),k in sorted(edges.items())],limits=limits,liberty_sha256=hashes,
        map_sha256=MAP_RECEIPT,physical_sha256=CHIP_JSON)
    if args.screen:
        origin=screen/args.mode/'reset.tcl'
        txt=origin.read_text()
        marker='estimate_parasitics -placement\n'
        must(sha(origin)==receipt['artifact_sha256'][args.mode+'/reset.tcl'] and txt.count(marker)==1,'Unbound STA prelude')
        prefix=(txt.split(marker)[0]+marker).replace(str(origin.parent),str(out))
        (out/'transfer.tcl').write_text(tcl(prefix,edges,out))
        corner_lib='ss_125C_3v00' if receipt['corner'].startswith('max_ss') else 'ff_n40C_3v60'
        expected={h for n,h in inputs.items() if n.endswith('/'+LIB_PREFIX+corner_lib+'.lib')}
        must(expected=={hashes[str(libs/(LIB_PREFIX+corner_lib+'.lib'))]},'STA and receiver Liberty differ')
        result.update(odb_sha256=sha(ob),screen_sha256=sha(screen/'result.json'),mode=args.mode,corner=receipt['corner'])
    (out/'topology.json').write_text(json.dumps(result,indent=1)+'\n')
    print(result['scope'],len(targets),'targets',len(edges),'arcs',len(producers),'source pins')


if __name__=='__main__':
    main()
