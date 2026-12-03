"""Check the source property, given a coherent current Gray/binary state and the exact local flush predicate."""
import check as c
from functools import lru_cache

def pointer(r,t,expected):
    tag=r+'/'+t+'/'
    out=lambda n:tag+n+'/Q'
    b0=out('binary_reg[0]')
    g0=out('gray_reg[0]')
    candidates=[x for x in (out('binary_reg[1]'),out('gray_reg[1]')) if x[:-1]+'D' in c.wire]
    c.ensure(len(candidates)==1,tag+' not folded on MSB')
    high=candidates[0]
    outputs=[b0,high,g0]
    ds={q:c.wire[q[:-1]+'D'] for q in outputs}
    es={q:c.wire[q[:-1]+'CE'] for q in outputs}
    resets=[c.wire[q[:-1]+'CLR'] for q in outputs]
    c.ensure(all(c.nodes[q][1]=='FDCE' for q in outputs),'unexpected source register type')
    c.ensure(len(set(resets))==1,tag+' pointer reset mismatch')
    combined=set(outputs)|set(expected)
    for d in [*ds.values(),*es.values()]:
        combined.update(c.support(d))
    inputs=sorted(combined)
    c.ensure(len(inputs)<=18,tag+' source truth exceeds configured evidence')
    c.ensure(all(c.nodes[q][2]==c.directions[r][0 if t=='writer' else 1] for q in inputs), tag+' foreign source controls')
    count=1<<len(inputs);mask=(1<<count)-1
    prim={q:(mask//((1<<(1<<i))+1))<<(1<<i) for i,q in enumerate(inputs)}
    @lru_cache(None)
    def tables(q):
        k,*v=c.nodes[q]
        if k=='REG':return prim[q]
        if k=='CONST':return mask if v[0]=='VCC' else 0
        c.ensure(k=='LUT',q+'unsupported source LUT')
        _,init,*pp=v
        if q.endswith('/O5'):pp=pp[:5]
        lut=int(init.split("'h")[1],16)
        vals=[tables(x) for x in pp]
        def mux(t,vs):
            if not vs:return mask if t&1 else 0
            n=1<<(len(vs)-1);x=vs[-1]
            return (mux(t,vs[:-1]) & (mask^x)) | (mux(t>>n,vs[:-1]) & x)
        return mux(lut,vals)
    def nxt(q):
        ce=tables(es[q])
        return (tables(ds[q])&ce)|(prim[q]&(mask^ce))
    now0,now1,nowg=(prim[q] for q in outputs)
    new0,new1,newg=(nxt(q) for q in outputs)
    coherent=mask^(now0^now1^nowg)
    active=mask
    for q,n in expected.items():active &= prim[q] if int(n) else (mask^prim[q])
    both=active & coherent
    bad_gray=new0^new1^newg
    old_bin=(mask^(new1^now1)) & (mask^(new0^now0))
    advance=(mask^(new1^(now1^now0))) & (new0^now0)
    c.ensure(not (bad_gray & coherent),tag+' bad registered Gray encoding')
    c.ensure(not (both & (mask^(old_bin|advance))),tag+' source skips or reverses a pointer')
    c.ensure(not ((mask^active) & coherent & (new0|new1|newg)),tag+' nonzero after synchronous clear')
    return len(inputs)

def audit():
    controls={}
    for ln in (c.p/'controls.tsv').read_text().splitlines():
        r,t,*k=ln.split('\t')
        controls[r,t]=dict(q.split('=') for q in k)
    controls[c.osc+'configuration','writer']={c.soc+'oscillator/control/clearing_reg/Q':0}
    want={(r, 'reader' if s=='writer' else 'writer') for r,s,k,*_ in c.find_rows()[0] if k.startswith('sync/')}
    return {tag:pointer(*tag,controls[tag]) for tag in sorted(want)}
if __name__=='__main__':
    result=audit()
    print('REGISTERED GRAY SOURCES VERIFIED',len(result),'two-bit pointer generators, including active hold/increment, clear-to-zero, and exact Gray code.',max(result.values()),'max independent inputs.')
