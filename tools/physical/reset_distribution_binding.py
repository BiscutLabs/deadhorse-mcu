"""Bind the proved two-stage Chisel release pipeline to actual mapped FFs."""
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from tools.physical.reset_replication import qualify
from tools.formal import validate_job

ROOT=Path(__file__).resolve().parents[2]


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_stages(module):
    ports=module['ports']
    if set(ports)!={'clk','parent_n','released'} or any(len(p['bits'])!=1 for p in ports.values()):
        raise ValueError('Wrong distribution module interface')
    if {p:v['direction'] for p,v in ports.items()}!={'clk':'input','parent_n':'input','released':'output'}:
        raise ValueError('Wrong distribution port directions')
    drivers={};state=[]
    for name,c in module['cells'].items():
        if c['type']=='$aldff':state.append((name,c))
        elif c['type'] not in ('$buf','$not','$logic_not'):
            raise ValueError('Unexpected distribution logic '+c['type'])
        for p,d in c['port_directions'].items():
            if d=='output':
                for bit in c['connections'][p]:
                    if bit in drivers:raise ValueError('Ambiguous distribution source bit')
                    drivers[bit]=(name,p)
    if len(state)!=2:raise ValueError('Distribution depth differs from proved depth two')
    def origin(bits):
        if len(bits)!=1:raise ValueError('Wide distribution control')
        bit=bits[0];inverted=False;seen=set()
        while bit in drivers:
            name,pin=drivers[bit];c=module['cells'][name]
            if c['type']=='$aldff':break
            if bit in seen:raise ValueError('Distribution source cycle')
            seen.add(bit)
            if pin!='Y' or len(c['connections']['A'])!=1:raise ValueError('Unsupported distribution buffer')
            inverted^=c['type']!='$buf';bit=c['connections']['A'][0]
        return bit,inverted
    stages=[];parent=ports['parent_n']['bits'][0];preceding='1'
    for index in range(2):
        matches=[(name,c) for name,c in state if origin(c['connections']['ALOAD'])==(parent,True)
                 and origin(c['connections']['D'])==(preceding,False)]
        if len(matches)!=1:raise ValueError('Missing or ambiguous parent-reset stage')
        name,c=matches[0];p=c['parameters'];v=c['connections']
        if (set(v)!={'Q','D','CLK','AD','ALOAD'} or v['AD']!=['0']
                or len(v['Q'])!=1 or origin(v['CLK'])!=(ports['clk']['bits'][0],False)
                or set(p)!={'WIDTH','CLK_POLARITY','ALOAD_POLARITY'}
                or any(int(p[k],2)!=1 for k in p)):
            raise ValueError('Changed distribution transition')
        alias=module['netnames'].get('release_stage_'+str(index))
        if alias is None or origin(alias['bits'])!=(v['Q'][0],False):
            raise ValueError('Distribution state alias mismatch')
        stages.append(name);preceding=v['Q'][0]
    if origin(ports['released']['bits'])!=(preceding,False):raise ValueError('Wrong distribution output stage')
    return stages


def bind(hierarchy, flat, mapped, proof, cold_start):
    proof=Path(proof);receipt=json.loads(proof.read_text())
    if receipt.get('status')!='pass':raise ValueError('Distribution proof did not pass')
    start_path=Path(cold_start);start=json.loads(start_path.read_text())
    if start.get('status')!='pass':raise ValueError('Missing four-state cold-start check')
    for field,base in [('input_sha256',ROOT),('artifact_sha256',start_path.parent)]:
        for name,h in start[field].items():
            path=Path(name) if Path(name).is_absolute() else base/name
            if sha(path)!=h:raise ValueError('Changed cold-start evidence '+name)
    if start['input_sha256'].get(str(proof.resolve()))!=sha(proof):
        raise ValueError('Cold-start evidence belongs to another proof')
    jobs={Path(r['command'][-1]).stem:r for r in receipt['runs'] if r['command'][0]=='sby'}
    for name,kind in [('correct','proof'),('cover','cover'),('corrupt','negative')]:
        r=jobs[name];validate_job(proof.parent/name,kind,r['returncode'],r['status'])
    for name,h in receipt['source_sha256'].items():
        if sha(ROOT/name)!=h:raise ValueError('Changed distribution proof source '+name)
    required='hw/lib/src/main/scala/deadhorse/lib/ResetDistribution.scala'
    if required not in receipt['source_sha256']:raise ValueError('Proof lacks production source')
    modules=hierarchy['modules'];instances=[];parents={};named=[]
    def node(path,b):return (path,b) if isinstance(b,int) else ('constant',b)
    def find(n):
        if n not in parents:parents[n]=n
        if parents[n]!=n:parents[n]=find(parents[n])
        return parents[n]
    def union(a,b):
        a=find(a);b=find(b)
        if a!=b:parents[b]=a
    def walk(typ,path):
        m=modules[typ]
        for name,n in {**m.get('netnames',{}),**m['ports']}.items():
            if len(n['bits'])==1:named.append((node(path,n['bits'][0]),path+'.'+name if path else name))
        if typ.startswith('ResetDistribution'):
            if not re.fullmatch(r'ResetDistribution(?:_\d+)?(?:\$.*)?',typ):
                raise ValueError('Unrecognized distribution specialization '+typ)
            stages=source_stages(m);instances.append((path,m,stages))
        for name,c in m.get('cells',{}).items():
            if c['type'] in modules and not int(modules[c['type']].get('attributes',{}).get('blackbox','0'),2):
                child=path+'.'+name if path else name
                for p,v in modules[c['type']]['ports'].items():
                    if p not in c['connections'] and v['direction']=='output':continue
                    if len(v['bits'])!=len(c['connections'][p]):raise ValueError('Hierarchy port width mismatch')
                    for a,b in zip(v['bits'],c['connections'][p]):union(node(child,a),node(path,b))
                walk(c['type'],child)
        # Slang uses explicit aliases; include only exact non-inverting buffers.
        for c in m.get('cells',{}).values():
            if c['type']=='$buf':
                a=c['connections']['A'];b=c['connections']['Y']
                if len(a)!=len(b):raise ValueError('Hierarchy buffer width mismatch')
                for x,y in zip(a,b):union(node(path,x),node(path,y))
    walk('DeadhorseSoc','')
    if not instances:raise ValueError('No production distribution instance')
    aliases=defaultdict(set)
    for n,name in named:aliases[find(n)].add(name)
    flat_aliases=defaultdict(set)
    for name,n in flat['netnames'].items():
        if len(n['bits'])==1:flat_aliases[n['bits'][0]].add(name)
    drivers={}
    for name,c in mapped['cells'].items():
        for p,d in c['port_directions'].items():
            if d=='output':
                for bit in c['connections'][p]:
                    if bit in drivers:raise ValueError('Multiple mapped drivers')
                    drivers[bit]=(name,p)
    alias_witness={}
    def bit(path,b):
        first={a:flat['netnames'][a]['bits'] for a in aliases[find(node(path,b))] if a in flat['netnames']}
        if not first or any(len(bs)!=1 for bs in first.values()) or len({bs[0] for bs in first.values()})!=1:
            raise ValueError('Missing/ambiguous intermediate aliases '+path+':'+str(b))
        intermediate=next(iter(first.values()))[0]
        candidates={a:mapped['netnames'][a]['bits'] for a in flat_aliases[intermediate]
                    if a in mapped['netnames']}
        if not candidates or any(len(bs)!=1 for bs in candidates.values()):
            raise ValueError('Missing mapped aliases '+path+':'+str(b))
        values={bs[0] for bs in candidates.values()}
        if len(values)!=1:raise ValueError('Ambiguous mapped aliases '+path+':'+str(b))
        alias_witness[path+':'+str(b)]=dict(source_to_flat=first,flat_to_mapped=candidates)
        return values.pop()
    selected=[];rows=[]
    merged=defaultdict(list)
    chains=[]
    for path,source,stages in sorted(instances,key=lambda row:row[0]):
        parent=bit(path,source['ports']['parent_n']['bits'][0]);clock=bit(path,source['ports']['clk']['bits'][0]);names=[];preceding='1'
        for index in range(2):
            q=bit(path,source['cells'][stages[index]]['connections']['Q'][0])
            if q not in drivers or drivers[q][1]!='Q':raise ValueError('Missing mapped distribution FF')
            name=drivers[q][0];qualify(mapped,names+[name]);c=mapped['cells'][name]
            if c['connections']['RN']!=[parent] or c['connections']['CLK']!=[clock] or c['connections']['D']!=[preceding]:
                raise ValueError('Changed mapped distribution ancestry')
            identity=dict(instance=path,stage=index,parent=parent,clock=clock)
            if any(r['stage']!=index or r['parent']!=parent or r['clock']!=clock for r in merged[name]):
                raise ValueError('Mixed distribution state merge')
            merged[name].append(identity)
            if name not in selected:selected.append(name)
            names.append(name);preceding=q
        if bit(path,source['ports']['released']['bits'][0])!=preceding:raise ValueError('Mapped release is not terminal state')
        if names[0]==names[1]:raise ValueError('Collapsed release depth')
        source_parent=find(node(path,source['ports']['parent_n']['bits'][0]))
        source_clock=find(node(path,source['ports']['clk']['bits'][0]))
        for old_names,old_parent,old_clock in chains:
            if set(names)&set(old_names) and (names!=old_names or source_parent!=old_parent or source_clock!=old_clock):
                raise ValueError('Partial or mixed source-chain merge')
        chains.append((names,source_parent,source_clock))
        rows.append(dict(instance=path,stages=names,clock=clock,source_parent_class=source_parent,source_clock_class=source_clock))
    return dict(status='pass',source_sha256=receipt['source_sha256'],proof_sha256=sha(proof),cold_start_sha256=sha(start_path),
                hierarchy_graph_sha256=hashlib.sha256(json.dumps(hierarchy,sort_keys=True).encode()).hexdigest(),
                intermediate_graph_sha256=hashlib.sha256(json.dumps(flat,sort_keys=True).encode()).hexdigest(),
                mapped_graph_sha256=hashlib.sha256(json.dumps(mapped,sort_keys=True).encode()).hexdigest(),
                checker_sha256=sha(__file__),replication_checker_sha256=sha(Path(__file__).with_name('reset_replication.py')),
                instances=rows,cells=selected,alias_witness=alias_witness,
                identical_stage_merges={n:r for n,r in merged.items() if len(r)>1},
                qualification='Exact two-stage source transition and mapped D/CLK/RN/polarity/aliases; no arbitrary FF may be replicated. Physical checks remain required.')
