from pathlib import Path
import csv,json,hashlib,sys
b=Path(sys.argv[1]);dcp=Path(sys.argv[2])
z=list(csv.DictReader((b/'directional.tsv').open(),delimiter='\t'))
directions={'button[0].stable_reg':'fall','core/soc/por/released_reg':'rise','core/soc/digital/subsystem/bist/hold_reg':'fall','core/soc/digital/subsystem/debugger/dm/i_dm_csrs/dmcontrol_q_reg[ndmreset]':'fall',**{'core/soc/digital/subsystem/channels_'+str(i)+'/channel/held_reg':'fall' for i in [0,1]}}
keys={(r['phase'],r['endpoint'],r['source'],r['transition'],r['delay']) for r in z}
expected={(str(p),'core/soc/resetDomains/aon/'+e+'/CLR',source+'/C',dr,d) for p in range(6) for e in ['first_reg','second_reg'] for source,dr in directions.items() for d in ['min','max']}
if len(z)!=144 or keys!=expected:raise ValueError('unexpected raw-clock/source/edge/endpoint coverage')
if any(r['to_clock']!='aon' or r['exception'] for r in z):raise ValueError('wrong clock or exception')
local=[ln.split('\t') for ln in (b/'local.tsv').read_text().splitlines()]
if len(local)!=38 or any(len(ln)!=5 or ln[4] for ln in local):raise ValueError('local history timing coverage changed')
raw_min={t:min((float(v['slack']),v['phase'],v['source'],v['endpoint']) for v in z if v['delay']==t) for t in ['min','max']}
loc_min={t:min((float(v[3]),v[0],v[1]) for v in local if v[2]==t) for t in ['min','max']}
passed=all(v[0]>=0 for v in [*raw_min.values(),*loc_min.values()])
data=dict(checkpoint=dcp.as_posix(),sha256=hashlib.sha256(dcp.read_bytes()).hexdigest(),status='pass' if passed else 'failed',raw_count=len(z),local_count=len(local),raw_min=raw_min,local_min=loc_min)
(b/'validated.json').write_text(json.dumps(data,indent=2))
print(data['status'],raw_min,loc_min)
sys.exit(0 if passed else 1)
