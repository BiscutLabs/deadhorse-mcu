from contextlib import contextmanager
import check as c

@contextmanager
def fault(table, key, bad):
    previous = table[key]
    table[key] = bad
    c.support.cache_clear()
    c.count_paths.cache_clear()
    try:
        yield
    finally:
        table[key] = previous
        c.support.cache_clear()
        c.count_paths.cache_clear()

def reject(label, table, key, bad, expected):
    with fault(table, key, bad):
        try:
            c.initial_audit(False)
        except ValueError as exc:
            if expected not in str(exc):
                raise
            print('REJECTED', label, str(exc))
            return
    raise ValueError('fault escaped '+label)

if __name__=='__main__':
    good=c.initial_audit(False)
    print('BASELINE ACCEPTED', sum(n for _,k,n in good if k.startswith('sync/')), 'Gray bits;',sum(n for _,k,n in good if k=='head_reg'),'scalar heads')
    j=c.soc+'debugger/transport/req/reader/sync/metastable_reg'
    q=j+'[0]/Q'
    reject('JTAG lane swapped',c.wire,j+'[0]/D',c.wire[j+'[1]/D'],'data reconverges')
    reject('stage attribute removed',c.nodes,q,('REG','FDCE','main8','',''),'stage flop')
    reject('extra stage-one fanout',c.fan,q,[*c.fan[q],'unexpected/D'],'stage-one fanout')
    h=c.osc+'commands/reader/head_reg'
    lut=c.wire[h+'/D']
    kind,ref,init,*ins=c.nodes[lut]
    reject('corrupt routed payload function',c.nodes,lut,(kind,ref,"64'h0",*ins),'payload truth table')
    key=next(k for k in c.times if k[1]==j+'[0]/D' and k[0].startswith(c.soc+'debugger/transport/req/writer/') and k[2]=='max')
    req,slack,delay,_=c.times[key]
    reject('missing crossing exception',c.times,key,[req,slack,delay,''],'crossing timing missing')
    print('NEGATIVE CONTROLS 5/5 detected')
