"""Bind T44 reset-source predicate proofs to the sealed production hierarchy.

This closes the USB-slot composition premises and checks common-clock source
state. It grants no timing exception and is not the complete reset-pin audit.
"""
import argparse
import copy
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
import time
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.formal import validate_job
from tools.physical.reset_distribution_binding import source_stages

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

class MissingMappedAlias(ValueError):pass

def common_roots(rows,clock):
    clocks={r['clock'] for r in rows};raws={r['raw'] for r in rows};source_raws={r['source_flat_raw'] for r in rows}
    if clocks!={clock} or len(raws)!=1:raise ValueError('Mapped slot release roots differ')
    if len(source_raws)!=1:raise ValueError('Source-flat slot reset inputs differ')
    return clocks,raws,source_raws

class SourceGraph:
    def __init__(self,hier,flat,mapped):
        self.mods=hier['modules'];self.flat=flat;self.mapped=mapped
        self.parent={};self.instances={};self.names=[];self.aliases=defaultdict(set)
        self.flat_aliases=defaultdict(set);self.witness={}
        self.walk('DeadhorseSoc','')
        # Slang can retain x & x at a connected module boundary. This exact
        # Boolean identity is an alias, not a new environmental premise.
        changed=True
        while changed:
            changed=False
            for path,(typ,m) in self.instances.items():
                for c in m.get('cells',{}).values():
                    if c['type'] not in ('$and','$or','$logic_and','$logic_or'):continue
                    v=c['connections']
                    if not (len(v['A'])==len(v['B'])==len(v['Y'])==1):continue
                    a,b,y=[self.node(path,v[p][0]) for p in ('A','B','Y')]
                    if self.find(a)==self.find(b) and self.find(a)!=self.find(y):self.union(a,y);changed=True
        self.fp={}
        changed=True
        while changed:
            changed=False
            for c in flat['cells'].values():
                v=c['connections'];typ=c['type']
                if typ=='$buf':pairs=zip(v['A'],v['Y'])
                elif typ in ('$and','$or','$logic_and','$logic_or') and len(v['A'])==len(v['B'])==len(v['Y'])==1 and self.flat_find(v['A'][0])==self.flat_find(v['B'][0]):pairs=[(v['A'][0],v['Y'][0])]
                else:continue
                for a,b in pairs:
                    a,b=self.flat_find(a),self.flat_find(b)
                    if a!=b:self.fp[b]=a;changed=True
        # Whole identical primitive pairs may merge during synthesis. Establish
        # their equality from the exact source transition and shared clock/reset
        # before joining aliases; never join arbitrary/partial state banks.
        requested={self.find(self.node(path,m['ports'][p]['bits'][0]))
                   for path,(typ,m) in self.instances.items()
                   if re.fullmatch(r'SocResetSlot(?:_\d+)?(?:\$.*)?',typ)
                   for p in ('reset_n','endpointReady')}
        pairs={};equal_nodes=[];self.release_merges=[]
        for path,(typ,m) in self.instances.items():
            if not re.fullmatch(r'ResetRelease(?:_\d+)?(?:\$.*)?',typ) or set(m['ports'])!={'clk','reset_n','released'}:continue
            if self.find(self.node(path,m['ports']['released']['bits'][0])) not in requested:continue
            normalized=copy.deepcopy(m);normalized['ports']['parent_n']=normalized['ports'].pop('reset_n')
            normalized['netnames']['release_stage_0']=normalized['netnames']['first']
            normalized['netnames']['release_stage_1']=normalized['netnames']['second']
            source_stages(normalized)
            key=tuple(self.find(self.node(path,m['ports'][p]['bits'][0])) for p in ('clk','reset_n'))
            qs=[self.node(path,m['netnames'][p]['bits'][0]) for p in ('first','second')]
            if key in pairs:
                prior,old=pairs[key]
                for a,b in zip(old,qs):self.union(a,b);equal_nodes.extend((a,b))
                self.release_merges.append(dict(first=prior,second=path))
            else:pairs[key]=(path,qs)
        self.equal_state_classes={self.find(n) for n in equal_nodes}
        for key,name,index in self.names:self.aliases[self.find(key)].add((name,index))
        for name,net in flat['netnames'].items():
            for i,b in enumerate(net['bits']):self.flat_aliases[self.flat_find(b)].add((name,i))
    def flat_find(self,b):
        if b not in self.fp:self.fp[b]=b
        if self.fp[b]!=b:self.fp[b]=self.flat_find(self.fp[b])
        return self.fp[b]
    def node(self,path,b):return (path,b) if isinstance(b,int) else ('constant',b)
    def find(self,n):
        if n not in self.parent:self.parent[n]=n
        if self.parent[n]!=n:self.parent[n]=self.find(self.parent[n])
        return self.parent[n]
    def union(self,a,b):
        a=self.find(a);b=self.find(b)
        if a!=b:self.parent[b]=a
    def walk(self,typ,path):
        m=self.mods[typ]
        # The mapper imports USB as a separately certified mapped island.
        # Its internal buffers are not source aliases in the main partition.
        # Keep the exact interface, and leave island internals to its existing
        # preservation certificate rather than crossing that cut by spelling.
        if re.fullmatch(r'Usb(?:_\d+)?(?:\$.*)?',typ):
            m=dict(ports=m['ports'],netnames=m['ports'],cells={})
        self.instances[path]=(typ,m)
        for name,n in {**m.get('netnames',{}),**m['ports']}.items():
            for i,b in enumerate(n['bits']):self.names.append((self.node(path,b),(path+'.' if path else '')+name,i))
        for name,c in m.get('cells',{}).items():
            child=(path+'.' if path else '')+name
            if c['type'] in self.mods and not int(self.mods[c['type']].get('attributes',{}).get('blackbox','0'),2):
                for p,v in self.mods[c['type']]['ports'].items():
                    if p not in c['connections'] and v['direction']=='output':continue
                    if len(v['bits'])!=len(c['connections'][p]):raise ValueError('Hierarchy width mismatch')
                    for x,y in zip(v['bits'],c['connections'][p]):self.union(self.node(child,x),self.node(path,y))
                self.walk(c['type'],child)
            if c['type']=='$buf':
                x,y=c['connections']['A'],c['connections']['Y']
                if len(x)!=len(y):raise ValueError('Alias width mismatch')
                for a,b in zip(x,y):self.union(self.node(path,a),self.node(path,b))
    def flat_bit(self,path,b):
        if isinstance(b,str):return b
        first={(n,i):self.flat_find(self.flat['netnames'][n]['bits'][i]) for n,i in self.aliases[self.find(self.node(path,b))]
               if n in self.flat['netnames'] and i<len(self.flat['netnames'][n]['bits'])}
        if not first or len(set(first.values()))!=1:raise ValueError('Missing/ambiguous source-to-flat bit '+path)
        self.witness[path+':'+str(b)]=dict(source_aliases=[(n,i,v) for (n,i),v in sorted(first.items())])
        return next(iter(first.values()))
    def resolve(self,path,b):
        if isinstance(b,str):return b
        cls=self.find(self.node(path,b))
        first={(n,i):self.flat_find(self.flat['netnames'][n]['bits'][i]) for n,i in self.aliases[cls]
               if n in self.flat['netnames'] and i<len(self.flat['netnames'][n]['bits'])}
        mids=set(first.values())
        if not first or len(mids)>1 and cls not in self.equal_state_classes:raise ValueError('Missing/ambiguous intermediate bit '+path)
        self.witness[path+':'+str(b)]=dict(source_aliases=[(n,i,v) for (n,i),v in sorted(first.items())],
                                        proved_identical_release_state=cls in self.equal_state_classes)
        candidates=set().union(*(self.flat_aliases[mid] for mid in mids))
        second={(n,i):self.mapped['netnames'][n]['bits'][i] for n,i in candidates
                if n in self.mapped['netnames'] and i<len(self.mapped['netnames'][n]['bits'])}
        if not second:raise MissingMappedAlias('Missing mapped bit '+path)
        if len(set(second.values()))!=1:raise ValueError('Ambiguous mapped bit '+path)
        self.witness[path+':'+str(b)]['mapped_aliases']=[(n,i,v) for (n,i),v in sorted(second.items())]
        return next(iter(second.values()))
    def port(self,path,p):
        bits=self.instances[path][1]['ports'][p]['bits']
        if len(bits)!=1:raise ValueError('Expected scalar port')
        return self.resolve(path,bits[0])

def topology(graph):
    cells=graph.mapped['cells'];drivers={}
    for name,c in cells.items():
        for p,d in c['port_directions'].items():
            if d=='output':
                for b in c['connections'][p]:
                    if b in drivers:raise ValueError('Multiple mapped drivers')
                    drivers[b]=(name,p)
    def ff(bit):
        if bit not in drivers or drivers[bit][1]!='Q':raise ValueError('Missing source flop')
        n,p=drivers[bit];c=cells[n]
        if c['type']!='gf180mcu_fd_sc_mcu7t5v0__dffrnq_1' or set(c['connections'])!={'D','Q','CLK','RN'}:
            raise ValueError('Unexpected reset-source flop '+n)
        return n,c
    def state(path,alias):
        m=graph.instances[path][1]
        bits=m['netnames'][alias]['bits']
        return [ff(graph.resolve(path,b)) for b in bits]
    slots=[p for p,(t,m) in graph.instances.items() if re.fullmatch(r'SocResetSlot(?:_\d+)?(?:\$.*)?',t)]
    if len(slots)!=1:raise ValueError('Expected one production USB slot')
    slot_module=graph.instances[slots[0]][1]
    needed={graph.find(graph.node(slots[0],slot_module['ports'][p]['bits'][0])) for p in ('reset_n','endpointReady')}
    roots=[];watchdogs=[];bootstraps=[]
    for path,(typ,m) in graph.instances.items():
        if re.fullmatch(r'ResetRelease(?:_\d+)?(?:\$.*)?',typ) and set(m['ports'])=={'clk','reset_n','released'}:
            if graph.find(graph.node(path,m['ports']['released']['bits'][0])) not in needed:continue
            # Scalar actual FF connections, rather than a synchronizer name.
            normalized=copy.deepcopy(m)
            normalized['ports']['parent_n']=normalized['ports'].pop('reset_n')
            normalized['netnames']['release_stage_0']=normalized['netnames']['first']
            normalized['netnames']['release_stage_1']=normalized['netnames']['second']
            source_stages(normalized)
            b=state(path,'second')
            if len(b)!=1:raise ValueError('Wide release')
            bn,bc=b[0];an,ac=ff(bc['connections']['D'][0]);clk=graph.port(path,'clk')
            inferred=False
            try:
                a=state(path,'first')
                if len(a)!=1 or a[0][0]!=an:raise ValueError('First-stage alias disagrees with actual D chain')
            except MissingMappedAlias:
                # A whole identical release pair can be CSE-merged. Its output
                # still binds uniquely; exact source topology and mapped D
                # identify the predecessor. Ambiguous aliases never use this.
                inferred=True
            source_raw=graph.flat_bit(path,m['ports']['reset_n']['bits'][0]);raw=ac['connections']['RN'][0]
            if not all(isinstance(x,int) for x in (clk,source_raw,raw)):raise ValueError('Constant release clock/reset')
            if an==bn or ac['connections']['D']!=['1'] or bc['connections']['D']!=ac['connections']['Q']:
                raise ValueError('Wrong release D chain')
            for c in (ac,bc):
                if c['connections']['CLK']!=[clk] or c['connections']['RN']!=[raw]:raise ValueError('Wrong release clock/reset')
            if graph.port(path,'released')!=bc['connections']['Q'][0]:raise ValueError('Wrong release output')
            roots.append(dict(instance=path,clock=clk,raw=raw,source_flat_raw=source_raw,output=bc['connections']['Q'][0],stages=[an,bn],
                              first_alias_pruned=inferred))
        elif re.fullmatch(r'WatchdogChannel(?:_\d+)?(?:\$.*)?',typ):
            held=state(path,'held');counter=state(path,'hold')
            if len(held)!=1 or len(counter)!=3:raise ValueError('Watchdog state width')
            n,c=held[0];clk=graph.port(path,'clk');raw=graph.port(path,'por_n')
            if graph.port(path,'resetHold')!=c['connections']['Q'][0]:raise ValueError('Reset hold is not registered')
            for _,f in held+counter:
                if f['connections']['CLK']!=[clk] or f['connections']['RN']!=[raw]:raise ValueError('Watchdog state clock/reset mismatch')
            watchdogs.append(dict(instance=path,cell=n,clock=clk,reset=raw,paused='pause' in m['ports']))
        elif re.fullmatch(r'ResetBootstrap(?:_\d+)?(?:\$.*)?',typ):
            # Bind the single selected clock of the predicate proof. The mux
            # itself is deliberately not certified by that proof.
            group=state(path,'stable')+state(path,'locked')+state(path,'edges')
            clocks={c['connections']['CLK'][0] for _,c in group};resets={c['connections']['RN'][0] for _,c in group}
            if len(clocks)!=1 or len(resets)!=1:raise ValueError('Bootstrap predicate state has different clocks/resets')
            bootstraps.append(dict(instance=path,cells=[n for n,c in group],clock=next(iter(clocks)),reset=next(iter(resets))))
    if len(slots)!=1 or len(bootstraps)!=1 or len(watchdogs)!=2:raise ValueError('Unexpected production source inventory')
    slot=slots[0];reset=graph.port(slot,'reset_n');endpoint=graph.port(slot,'endpointReset_n');ready=graph.port(slot,'endpointReady')
    if reset!=endpoint:raise ValueError('Slot still has a raw endpoint contribution')
    selected=[[r for r in roots if r['output']==bit] for bit in (reset,ready)]
    if any(not rows for rows in selected):raise ValueError('Missing slot release topology')
    clocks,raws,source_raws=common_roots([r for rows in selected for r in rows],graph.port(slot,'clk'))
    for a in roots:
        if a['first_alias_pruned'] and not any(b['stages']==a['stages'] and not b['first_alias_pruned'] for b in roots):
            raise ValueError('Missing complete alias-bound counterpart for merged release')
        for b in roots:
            if set(a['stages'])&set(b['stages']) and a['stages']!=b['stages']:raise ValueError('Partial release-state merge')
    return dict(watchdogs=watchdogs,bootstraps=bootstraps,usb_slot=dict(instance=slot,reset=reset,ready=ready,
                roots=selected,raw=next(iter(raws)),source_flat_raw=next(iter(source_raws)),clock=next(iter(clocks))),
                scope='Predicate topology and USB common-reset composition premises only. Source-flat equality and common mapped RN are separate witnesses; raw-cone semantic ancestry remains in the complete reset audit. No timing exception.')

def main(a):
    started=time.monotonic()
    base=(ROOT/a.map).resolve();out=(ROOT/a.output).resolve();out.relative_to(ROOT/'build');out.mkdir(parents=True,exist_ok=False)
    r=json.loads((base/'result.json').read_text());inputs={str(base/'result.json'):sha(base/'result.json')}
    if r.get('status')!='mapped' or sha(base/'canonical.json')!=r.get('mapped_sha256'):raise ValueError('Incomplete or changed producer map')
    inputs[str(base/'canonical.json')]=sha(base/'canonical.json')
    for n in ('hier.json','flat.json','unbuffered.json'):
        if r['checkpoint_sha256'].get(n)!=sha(base/n):raise ValueError('Unsealed mapping checkpoint '+n)
        inputs[str(base/n)]=sha(base/n)
    for field in ('input_sha256','emitted_sha256'):
        for n,h in r[field].items():
            p=ROOT/n.removeprefix('/work/')
            if sha(p)!=h:raise ValueError('Stale production source '+n)
            inputs[str(p)]=h
    proofs=(ROOT/a.proofs).resolve()
    for case in ('watchdog','watchdog-paused','bootstrap','bootstrap-qualified','usb-slot'):
        folder=proofs/case;receipt=json.loads((folder/'result.json').read_text())
        if receipt['status']!='pass' or receipt['configuration']!=[case]:raise ValueError('Missing matching proof')
        inputs[str(folder/'result.json')]=sha(folder/'result.json')
        for n,h in receipt['source_sha256'].items():
            if sha(ROOT/n)!=h:raise ValueError('Stale reset predicate source '+n)
            inputs[str(ROOT/n)]=h
        for n,h in receipt['artifact_sha256'].items():
            if sha(folder/n)!=h:raise ValueError('Changed proof artifact')
            inputs[str(folder/n)]=h
        for row in receipt['runs']:
            if row['command'][0]=='sby':
                label=Path(row['command'][-1]).stem
                validate_job(folder/label,dict(correct='proof',corrupt='negative',cover='cover')[label],row['returncode'],row['status'])
    inputs[str(Path(__file__).resolve())]=sha(__file__)
    inputs[str(ROOT/'tools/physical/reset_distribution_binding.py')]=sha(ROOT/'tools/physical/reset_distribution_binding.py')
    graph=SourceGraph(json.loads((base/'hier.json').read_text()),json.loads((base/'flat.json').read_text())['modules']['DeadhorseSoc'],
                      json.loads((base/'unbuffered.json').read_text())['modules']['DeadhorseSoc'])
    result=topology(graph)
    result['source_identical_release_pairs']=graph.release_merges
    # Mutate actual mapped pin connections, never the source text or receipts.
    # Restore each pin before the next control and before sealing the result.
    faults=[]
    slot_root=result['usb_slot']['roots'][0][0]
    trials=[('release-data-chain',slot_root['stages'][1],'D',['0']),
            ('release-clock',slot_root['stages'][1],'CLK',['0']),
            ('release-reset-mismatch',slot_root['stages'][1],'RN',['0']),
            ('bootstrap-common-clock',result['bootstraps'][0]['cells'][0],'CLK',['0']),
            ('watchdog-registered-output',result['watchdogs'][0]['cell'],'Q',['0'])]
    for label,name,pin,value in trials:
        cell=graph.mapped['cells'][name];saved=cell['connections'][pin]
        cell['connections'][pin]=value
        try:topology(graph)
        except ValueError as error:faults.append(dict(name=label,rejected=str(error)))
        else:raise ValueError('Binding accepted mutation '+label)
        finally:cell['connections'][pin]=saved
    path=slot_root['instance'];saved=graph.instances[path];typ,module=saved
    altered=copy.deepcopy(module);altered['ports']['reset_n']['bits']=module['ports']['clk']['bits'][:]
    graph.instances[path]=(typ,altered)
    try:topology(graph)
    except ValueError as error:faults.append(dict(name='inconsistent-source-reset-port',rejected=str(error)))
    else:raise ValueError('Binding accepted unequal source raw reset')
    finally:graph.instances[path]=saved
    rows=copy.deepcopy([r for group in result['usb_slot']['roots'] for r in group])
    slot=result['usb_slot']['instance'];sm=graph.instances[slot][1]
    different=graph.flat_bit(slot,sm['ports']['clk']['bits'][0])
    if different==rows[0]['source_flat_raw']:raise ValueError('Collector fault has no distinct source bit')
    rows[0]['source_flat_raw']=different
    try:common_roots(rows,result['usb_slot']['clock'])
    except ValueError as error:
        if str(error)!='Source-flat slot reset inputs differ':raise
        faults.append(dict(name='collector-unequal-source-raw-bit',rejected=str(error),scope='Collector input fault; mapped pin faults are separate'))
    else:raise ValueError('Collector accepted unequal source reset inputs')
    if topology(graph)!={k:v for k,v in result.items() if k!='source_identical_release_pairs'}:raise ValueError('Fault control did not restore graph')
    result['negative_controls']=faults
    (out/'aliases.json').write_text(json.dumps(graph.witness,indent=2)+'\n')
    if any(sha(n)!=h for n,h in inputs.items()):raise ValueError('Inputs changed while binding')
    result.update(status='pass',input_sha256=inputs,artifact_sha256={'aliases.json':sha(out/'aliases.json')},seconds=time.monotonic()-started)
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print('PASS reset-source topology and USB-slot production premises; no timing exception')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('map','proofs','output'):p.add_argument('--'+n,required=True)
    main(p.parse_args())
