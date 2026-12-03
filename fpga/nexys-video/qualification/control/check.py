"""Read Vivado's routed LUT truths and timing. Never waive by family/substring."""
from collections import defaultdict, Counter
from functools import lru_cache
from itertools import product
from pathlib import Path
import argparse, re, sys

p = Path(__file__).resolve().parent
parser=argparse.ArgumentParser(description=__doc__, add_help=False)
parser.add_argument('--evidence', type=Path, default=p)
options,_=parser.parse_known_args()
evidence_dir=options.evidence.resolve()
root = 'core/soc/'
osc = root + 'clocks/executor/'
soc = root + 'digital/subsystem/'
directions = {
    osc+'commands': ('aon','main8'), osc+'completions': ('main8','aon'),
    osc+'configuration': ('aon','mmcm48'), soc+'leaf/requests': ('aon','main8'),
    soc+'leaf/responses': ('main8','aon'), soc+'toAon/requests': ('main8','aon'),
    soc+'toAon/responses': ('aon','main8'), soc+'bist/fifo': ('aon','main8'),
    soc+'debugger/transport/req': ('tck','main8'), soc+'debugger/transport/resp': ('main8','tck'),
}
def ensure(test, message):
    if not test:
        raise ValueError(message)
def bits(name):
    match=re.search(r'\[(\d+):(\d+)\]',name)
    if not match: return [name]
    return [name[:match.start()]+f'[{i}]'+name[match.end():] for i in range(int(match[2]),int(match[1])+1)]
nodes, wire, times, fan = {}, {}, {}, {}
for row in (evidence_dir/'routed.tsv').read_text().splitlines():
    kind, ident, *more=row.split('\t')
    if kind in ('REG','CONST','LUT','UNSUPPORTED'): nodes[ident]=(kind,*more)
    if kind=='WIRE': wire[ident]=more[0]
    if kind=='TIME': times[ident,more[0],more[1]]=more[2:]
    if kind=='FAN': fan[ident]=more

@lru_cache(None)
def support(pin):
    kind,*values=nodes[pin]
    if kind=='CONST': return set()
    if kind=='REG': return {pin}
    ensure(kind=='LUT','unsupported logic '+pin)
    return set().union(*(support(q) for q in values[2:]))
def val(pin,v):
    kind,*values=nodes[pin]
    if kind=='REG': return int(v[pin])
    if kind=='CONST': return int(values[0]=='VCC')
    ensure(kind=='LUT','unsupported '+pin)
    _,init,*pp=values
    if pin.endswith('/O5'): pp=pp[:5]
    table=int(init.split("'h")[1],16)
    return (table>>sum(val(q,v)<<i for i,q in enumerate(pp)))&1
@lru_cache(None)
def count_paths(pin,reg):
    if pin==reg: return 1
    kind,*args=nodes[pin]
    if kind!='LUT': return 0
    return sum(count_paths(q,reg) for q in args[2:])
def quality(delay,endpoint,leg,kind):
    requirement,slack,path_delay,exception=times[delay,endpoint,leg]
    ensure(float(slack)>=0,'negative slack '+endpoint)
    if kind=='cross':
        ensure(exception.startswith('MaxDelay Path ') and exception.endswith(' -datapath_only') and 0<float(requirement)<=20.834 and float(path_delay)<=20.834, 'crossing timing missing '+endpoint)
    else: ensure(not exception, 'relaxed interstage timing '+endpoint)
def find_rows():
    rows=[]; allcritical=Counter()
    for line in (evidence_dir/'fresh-cdc.rpt').read_text().splitlines():
        if line.startswith('Source Clock:'): sc=line.split(':',1)[1].strip()
        if line.startswith('Destination Clock:'): dc=line.split(':',1)[1].strip()
        s=line.split()
        if len(s)>3 and s[0].isdigit() and s[2]=='Critical':
            allcritical[s[1]]+=1
            m=re.fullmatch(r'(.+)/(reader|writer)/(sync/metastable_reg|head_reg)(?:\[[\d:]+\])?/D',s[-1])
            if m:
                rows.append((m[1],m[2],m[3],sc,dc,s[1],s[-2],s[-1]))
    return rows,allcritical
def initial_audit(verbose):
    rows, allcritical=find_rows()
    ensure(allcritical and rows,'no critical inventory in report')
    ensure(set(r[0] for r in rows)==set(directions),'unexpected FIFOs')
    groups=defaultdict(list)
    for root, side, kind, sc,dc, rule, f,t in rows:
        want=directions[root] if side=='reader' else directions[root][::-1]
        ensure(want==(sc,dc),f'{root} wrong domains {sc} {dc}')
        ensure(rule in ('CDC-1','CDC-4'),'unexpected CDC rule '+rule)
        for src,dst in zip(bits(f),bits(t),strict=True):
            groups[root,side,kind,sc,dc].append((src,dst))
    reached={(r,s,k) for (r,s,k,_,_) in groups}
    expected_groups={(r,s,'sync/metastable_reg') for r in directions for s in ('reader','writer') if not (r==osc+'configuration' and s=='writer')}
    expected_groups.update((osc+n,'reader','head_reg') for n in ('commands','completions'))
    ensure(reached==expected_groups,'FIFO report groups changed; review exact endpoints')
    skew_blocks=re.split(r'(?m)^Id: \d+\s*$',(evidence_dir/'fresh-skew.rpt').read_text())[1:]
    allowed = {}
    with (p/'controls.tsv').open() as f:
        for line in f:
            if line.startswith('#') or not line.strip(): continue
            fields=line.rstrip('\n').split('\t')
            allowed[fields[0],fields[1]]=dict(q.split('=',1) for q in fields[2:])
    evidence=[]
    for (root,side,kind,sc,dc),ends in groups.items():
        remote='reader' if side=='writer' else 'writer'
        tag=root+'/'+side
        if kind=='sync/metastable_reg':
            ensure(len(ends)==2 and len({x[1] for x in ends})==2,tag+' Gray bus width')
            skew=[s for s in skew_blocks if f'{tag}/sync/metastable_reg* ' in s.splitlines()[1]]
            ensure(len(skew)==1 and 'Endpoints: 2' in skew[0] and 'Requirement: 20.833ns' in skew[0] and 'Slack (MET)' in skew[0],tag+' missing bus skew')
            measured=[]
            for label in ('Endpoint','Reference'):
                pair = []
                for end in ('Source','Destination'):
                    found=re.findall(r'^  '+label+' '+end+r':\s+(\S+)',skew[0],re.M)
                    ensure(len(found)==1,tag+' missing per-lane skew evidence')
                    pair+=found
                measured.append(tuple(pair))
            ensure(set(measured)==set(ends),tag+' skew pair mismatch')
            verify=set()
            for src,dst in ends:
                lane=int(re.search(r'\[(\d+)\]/D$',dst)[1])
                ensure(dst==f'{tag}/sync/metastable_reg[{lane}]/D' and lane in (0,1),'bad gray receiver')
                legal={f'{root}/{remote}/gray_reg[{lane}]/C'}
                if lane==1: legal.add(f'{root}/{remote}/binary_reg[1]/C')
                ensure(src in legal,'illegal Gray launch '+src)
                incoming=src[:-1]+'Q'
                first=dst[:-2]; second=first.replace('metastable_reg','stable_reg')
                ensure(nodes[incoming][2]==sc,'bad source clock')
                ensure(fan[first+'/Q']==[second+'/D'],first+' stage-one fanout')
                ensure(wire[first+'/CLR']==wire[second+'/CLR'],'unequal stage reset')
                for c,d in ((first,incoming),(second,first+'/Q')):
                    reg=nodes[c+'/Q']
                    ensure(reg[:2]==('REG','FDCE') and reg[2:]==(dc,'1',''),c+' stage flop')
                    ensure(nodes[wire[c+'/CE']]==('CONST','VCC'),c+' stage enable')
                    dp=wire[c+'/D']
                    ctrl=support(dp)-{d}
                    ensure(count_paths(dp,d)==1,'data reconverges before '+c)
                    ensure(all(nodes[k][2]==dc for k in ctrl),'foreign clear '+c)
                    for q in ctrl:
                        for leg in ('min','max'): quality(q[:-1]+'C',c+'/D',leg,'local')
                    if verbose: print('CTRL',root,side,*sorted(ctrl),sep='\t')
                    expected=allowed.get((root,side),{})
                    ensure(set(expected)==ctrl, c+' unrecognized synchronous qualifier '+str(ctrl))
                    for abc in product((0,1),repeat=len(ctrl)):
                        state=dict(zip(sorted(ctrl),abc))
                        en=all(state[k]==int(value) for k,value in expected.items())
                        for datum in (0,1):
                            ensure(val(dp,state|{d:datum})==(datum and en),c+' gating truth table')
                quality(src,dst,'max','cross')
                for leg in ('min','max'): quality(first+'/C',second+'/D',leg,'local')
                verify.add(lane)
            ensure(verify=={0,1},tag+' missing bit')
        else:
            ensure(root in (osc+'commands',osc+'completions') and side=='reader' and len(ends)==1,'unexpected payload')
            h=tag+'/head_reg'; hp=wire[h+'/D']
            ensure(nodes[h+'/Q'][1:3]==('FDCE',dc) and nodes[wire[h+'/CE']]==('CONST','VCC'),'unexpected head control')
            sources=support(hp)
            memories=[f'{root}/writer/memory_{i}_reg/Q' for i in (0,1)]
            ensure(all(nodes[q][2]==sc for q in memories) and {q for q in sources if nodes[q][2]!=dc}==set(memories), 'foreign payload')
            c=allowed[(root,side)]
            r0=tag+'/binary_reg[0]/Q'; valid=tag+'/present_reg/Q'
            gray=[tag+f'/gray_reg[{i}]/Q' for i in (0,1)]
            sync=[tag+f'/sync/stable_reg[{i}]/Q' for i in (0,1)]
            ensure(sources==set(memories+gray+sync+[r0,valid,h+'/Q'])|set(c),'head cone '+str(sources))
            for abc in product((0,1),repeat=len(sources)):
                v=dict(zip(sorted(sources),abc))
                active=all(v[k]==int(value) for k,value in c.items())
                available=not v[valid] and any(v[a]!=v[b] for a,b in zip(gray,sync))
                expected=(v[memories[v[r0]]] if available else v[h+'/Q']) if active else 0
                ensure(val(hp,v)==expected,'payload truth table '+h)
            for q in sources-set(memories):
                for leg in ('min','max'): quality(q[:-1]+'C',h+'/D',leg,'local')
            for i,mem in enumerate(memories):
                prefix=root+'/writer/'
                words=wire[mem[:-1]+'D']
                ensure(nodes[mem][:3]==('REG','FDRE',sc) and nodes[wire[mem[:-1]+'CE']]==('CONST','VCC') and nodes[wire[mem[:-1]+'R']]==('CONST','GND'),mem+' wrong word controls')
                addr=prefix+'binary_reg[0]/Q'
                ready=prefix+'canPush_reg/Q'
                if root==osc+'commands':
                    clear=soc+'oscillator/control/clearing_reg/Q'
                    data=soc+'oscillator/control/gate_reg/Q'
                    busy,known,applied,closed=[osc+k+'_reg/Q' for k in ('busy','known','applied','safelyClosed')]
                    inputs={mem,addr,ready,clear,data,busy,known,applied,closed}
                else:
                    clear=osc+'dividedClear_s/stable_reg/Q'
                    data=osc+'gate/reply_reg/Q'
                    done=osc+'gate/done_reg/Q'
                    inputs={mem,addr,ready,clear,data,done}
                ensure(support(words)==inputs and all(nodes[q][2]==sc for q in inputs),mem+' unexpected write cone')
                for abc in product((0,1),repeat=len(inputs)):
                    v=dict(zip(sorted(inputs),abc))
                    push=(not v[busy] and (not v[known] or v[data]!=v[applied] or (not v[data] and not v[closed]))) if root==osc+'commands' else v[done]
                    take=(v[addr]==i and v[ready] and not v[clear] and push)
                    ensure(val(words,v)==(v[data] if take else v[mem]),mem+' unexpected write truth table')
                ensure(set(fan[mem])=={h+'/D', mem[:-1]+'D'}, mem+' unexpectedly fans out')
                quality(mem[:-1]+'C',h+'/D','max','cross')
        evidence.append((tag,kind,len(ends)))
    return evidence
if __name__=='__main__':
    covered=initial_audit('--verbose' in sys.argv)
    rows,crit=find_rows()
    print(f'Proved structural/timing patterns on {sum(n for _,k,n in covered if k.startswith("sync/"))} Gray bits and {sum(n for _,k,n in covered if k=="head_reg")} scalar payload heads. {len(rows)} FIFO report rows, {sum(crit.values())-len(rows)} other critical rows without disposition here.')
    if '--verbose' in sys.argv: print(covered)
