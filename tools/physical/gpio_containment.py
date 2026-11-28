"""Check that each mapped AON pulse capture can escape only through the two AON sampling flops."""
import argparse
from collections import defaultdict
from hashlib import file_digest
from itertools import product
import json
from pathlib import Path
import re
import sys
import time

ROOT = next(p for p in Path(__file__).resolve().parents if (p/'AGENTS.md').exists())
sys.path.insert(0,str(ROOT/'tools/physical'))
from scan_cells import expression, groups, model, PREFIX


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream,'sha256').hexdigest()


def one(bits):
    if len(bits)!=1 or not isinstance(bits[0],int):
        raise ValueError(f'Expected one signal bit: {bits}')
    return bits[0]


class Graph:
    def __init__(self,module,bodies):
        self.module=module
        self.cells=module['cells']
        self.bodies=bodies
        self.drivers=defaultdict(list)
        self.loads=defaultdict(list)
        self.ports={b for p in module['ports'].values() for b in p['bits'] if isinstance(b,int)}
        for name,c in self.cells.items():
            for pin,bits in c['connections'].items():
                direction=c['port_directions'][pin]
                for bit in bits:
                    if isinstance(bit,int):
                        if direction in ('output','inout'): self.drivers[bit].append((name,pin))
                        if direction in ('input','inout'): self.loads[bit].append((name,pin))
        self.comb={}

    def alias(self,name):
        return one(self.module['netnames'][name]['bits'])

    def driver(self,b):
        drivers=self.drivers[b]
        if len(drivers)!=1:
            raise ValueError(f'Missing or multiple drivers of {b}: {drivers}')
        return drivers[0]

    def flop(self,b,clock,async_pin):
        name,pin=self.driver(b)
        cell=self.cells[name]
        ff,pins=model(self.bodies[cell['type']])
        action='clear' if async_pin=='RN' else 'preset'
        expected={'clocked_on':'CLK','next_state':'D',action:f'(!{async_pin})'}
        if ff!=expected or pin!='Q' or pins['Q']!=('output','IQ1') or set(pins)!=set(cell['connections']):
            raise ValueError('Wrong flop polarity or semantics: '+name)
        if one(cell['connections']['CLK'])!=clock:
            raise ValueError('Wrong AON clock: '+name)
        return name,cell['connections']

    def function(self,name):
        cell=self.cells[name]
        kind=cell['type']
        if kind not in self.comb:
            body=self.bodies.get(kind)
            if not body or not kind.startswith(PREFIX) or re.search(r'\b(?:ff|ff_bank|latch|latch_bank|statetable)\s*\(',body):
                raise ValueError('Unexpected observer: '+name)
            outputs=[(p,d) for p,d in groups(body,'pin') if re.search(r'\bdirection\s*:\s*output',d)]
            if len(outputs)!=1 or 'three_state' in outputs[0][1]:
                raise ValueError('Unsupported combinational driver: '+name)
            out,definition=outputs[0]
            func,=re.findall(r'\bfunction\s*:\s*"([^"]+)"',definition)
            self.comb[kind]=(out,func)
        return self.comb[kind]

    def eval_data(self,bit,assign,visiting):
        if bit in assign:
            return assign[bit]
        if bit in ('0','1'):
            return bit=='1'
        if bit in visiting or bit in self.ports:
            raise ValueError('Unqualified feedback dependency or loop')
        name,pin=self.driver(bit)
        out,function=self.function(name)
        if pin!=out:
            raise ValueError('Wrong feedback output: '+name)
        cell=self.cells[name]
        values={p:self.eval_data(b[0],assign,visiting|{bit}) for p,b in cell['connections'].items()
                if cell['port_directions'][p]=='input' and len(b)==1}
        return expression(function,values)

    def channel(self,base,clock):
        raw,meta,stable,ready,enable,clear=(self.alias(base+n) for n in
            ('captured','sync.metastable','_sync_out','ready','enable','clear'))
        capture,cap=self.flop(raw,clock,'SETN')
        first,ff1=self.flop(meta,clock,'RN')
        second,ff2=self.flop(stable,clock,'RN')
        if len({raw,meta,stable,ready,enable,clear})!=6 or len({capture,first,second})!=3:
            raise ValueError('Shorted capture/synchronizer bits')
        if one(ff1['D'])!=raw or one(ff2['D'])!=meta:
            raise ValueError('Wrong stage D or sampling polarity')
        if meta in self.ports or self.loads[meta]!=[(second,'D')]:
            raise ValueError('Extra observer of metastable stage')
        if not self.loads[stable]:
            raise ValueError('Unobserved stable stage')
        ends=set()
        gates=set()
        def follow(bit,seen):
            if bit in seen:
                raise ValueError('Combinational loop from capture')
            if bit in self.ports:
                raise ValueError('Unsynchronized capture visible on top port')
            self.driver(bit)
            if not self.loads[bit]:
                raise ValueError('Unaccounted terminal in capture cone')
            for name,pin in self.loads[bit]:
                if (name,pin) in ((capture,'D'),(first,'D')):
                    ends.add((name,pin))
                else:
                    out,_=self.function(name)
                    gates.add(name)
                    follow(one(self.cells[name]['connections'][out]),seen|{bit})
        follow(raw,set())
        if ends!={(capture,'D'),(first,'D')}:
            raise ValueError('Missing capture-to-own-D hold path or synchronizer')
        # Every external input to the self-feedback is explicitly bound.
        # The capture D may hold its old value or clear; it cannot set itself.
        count=0
        for q,r,e,c,s in product((False,True),repeat=5):
            inputs=dict(zip((raw,ready,enable,clear,stable),(q,r,e,c,s)))
            if self.eval_data(one(cap['D']),inputs,set())!=(q and r and e and not(c and s)):
                raise ValueError('Wrong capture hold/clear Boolean equation')
            count+=1
        return dict(capture=capture,stage1=first,stage2=second,clock_bit=clock,
                    feedback_gates=sorted(gates),terminals=sorted(ends),feedback_assignments=count)

    def audit(self):
        root='i_chip_core.soc.digital.subsystem.'
        clock=self.alias(root+'powerReset.clk')
        lanes={str(i):self.channel(root+'aonGpio.c'+('_'+str(i) if i else '')+'.',clock) for i in range(6)}
        captures={v['capture'] for v in lanes.values()}
        sources={n for n,c in self.cells.items() if 'SETN' in c['connections']
                 and re.search(r'/CdcPulseCapture(?:_\d+)?\.sv:',c.get('attributes',{}).get('src',''))}
        if captures!=sources or len(captures)!=6 or len({v[k] for v in lanes.values() for k in ('stage1','stage2')})!=12:
            raise ValueError('Incomplete/aliased GPIO capture or synchronizer inventory')
        return lanes


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--map',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    directory=args.map.resolve()
    directory.relative_to(ROOT/'build')
    out=args.output.resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(parents=True,exist_ok=False)
    start=time.monotonic()
    path=directory/'mapped.json'
    receipt=directory/'result.json'
    r=json.loads(receipt.read_bytes())
    if r['status']!='pass' or r['artifact_sha256']['mapped.json']!=digest(path):
        raise ValueError('Unauthenticated chip mapping')
    lib,=[ROOT/p for p in r['input_sha256'] if p.endswith('.lib') and 'gf180mcu_fd_sc_mcu7t5v0/' in p]
    if digest(lib)!=r['input_sha256'][lib.relative_to(ROOT).as_posix()]:
        raise ValueError('Unauthenticated Liberty')
    module=json.loads(path.read_bytes())['modules']['chip_top']
    graph=Graph(module,dict(groups(lib.read_text(),'cell')))
    lanes=graph.audit()
    fault_results=controls(graph,lanes['0'])
    result=dict(status='pass',sha256={str(p):digest(p) for p in (path,receipt,lib,Path(__file__),ROOT/'tools/physical/scan_cells.py',ROOT/'tools/timing/usb_boundary.py')},
                lanes=lanes,faults=fault_results,seconds=time.monotonic()-start,
                qualification='Mapped Boolean topology and storage polarity only; no STA exception or analog pulse-capture/MTBF claim')
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print('PASS six AON capture cones and '+str(len(fault_results))+' injected graph faults')


def controls(g,lane):
    # Change real receiving pins in shallow copies of the mapped graph. Each
    # run rebuilds the fanout index, so mutations cannot inherit a cached pass.
    cap,meta,stable=(lane[k] for k in ("capture","stage1","stage2"))
    raw=one(g.cells[cap]["connections"]["Q"])
    first_q=one(g.cells[meta]["connections"]["Q"])
    second_q=one(g.cells[stable]["connections"]["Q"])
    ready=g.alias("i_chip_core.soc.digital.subsystem.aonGpio.c.ready")
    other,port=g.driver(ready)
    if port!="Q" or other in (cap,meta,stable):
        raise ValueError("Negative-control target is not the ready register")
    feedback=next(n for n in lane["feedback_gates"] if g.cells[n]["type"].endswith("__aoi211_1"))
    loopbit=one(g.cells[feedback]["connections"]["ZN"])
    fixtures={
        "raw_to_unrelated_D": (other,"D",raw,"Unexpected observer"),
        "raw_to_async_pin": (other,"RN",raw,"Unexpected observer"),
        "comb_escape_to_D": (other,"D",loopbit,"Unexpected observer"),
        "first_stage_extra_clock_load": (other,"CLK",first_q,"Extra observer"),
        "stage2_bypass": (stable,"D",raw,"Wrong stage D"),
        "stage2_wrong_clock": (stable,"CLK",ready,"Wrong AON clock"),
        "feedback_wrong_kill": (feedback,"C",second_q,"Wrong capture hold/clear"),
        "feedback_comb_loop": (feedback,"A1",loopbit,"Combinational loop"),
        "raw_package_observer": (None,None,raw,"visible on top port"),
        "stage1_package_observer": (None,None,first_q,"Extra observer"),
        "capture_select_on_clock": (cap,"CLK",ready,"Wrong AON clock"),
        "first_stage_async_set_instead_of_clear": (meta,None,None,"Wrong flop polarity"),
    }
    results={}
    for label,(name,pin,bit,error) in fixtures.items():
        altered=dict(g.module)
        if name is None:
            altered["ports"]={**g.module["ports"],"fault_package_out":{"direction":"output","bits":[bit]}}
        else:
            cell=dict(g.cells[name])
            if pin is None:
                cell["type"]=PREFIX+"dffsnq_1"
            else:
                cell["connections"]={**cell["connections"],pin:[bit]}
            altered["cells"]={**g.cells,name:cell}
        try:
            Graph(altered,g.bodies).audit()
        except (KeyError,ValueError) as exc:
            if error not in str(exc):
                raise ValueError(f"{label} produced unrelated failure: {exc}") from exc
            results[label]=str(exc)
        else:
            raise ValueError("Missed graph fault: "+label)
    return results

if __name__=='__main__':
    main()
