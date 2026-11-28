"""T44 registered reset-source equivalence and production USB-slot binding."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from tools.formal import prove_block

CASES={
 'watchdog':('WatchdogResetSourceFormal',1,2,False,('por_n','reset_n')),
 'watchdog-paused':('WatchdogResetSourceFormal',1,2,False,('por_n','reset_n')),
 'bootstrap':('BootstrapResetSourceFormal',1,1,True,('pin_n','por_n','cold_n','released_n')),
 'bootstrap-qualified':('BootstrapResetSourceFormal',1,1,True,('pin_n','por_n','cold_n','released_n')),
 'usb-slot':('UsbSlotResetSourceFormal',16,2,False,('reset_n',)),
}

def main(case,output):
    out=(ROOT/output).resolve();out.relative_to(ROOT/'build')
    if out.exists():raise ValueError('Refuse to overwrite proof evidence')
    paths=[Path(__file__),ROOT/'hw/lib/formal/ResetSourceFormal.scala',ROOT/'hw/lib/src/main/scala/deadhorse/lib/Cdc.scala',
           ROOT/'hw/ip/watchdog/src/main/scala/deadhorse/watchdog/WatchdogChannel.scala',
           ROOT/'hw/ip/osc_ctrl/src/main/scala/deadhorse/osc_ctrl/ResetBootstrap.scala',
           ROOT/'hw/top/reference/src/main/scala/deadhorse/top/SocI1Support.scala',
           ROOT/'hw/top/reference/src/main/scala/deadhorse/top/SocI1Peripherals.scala',
           ROOT/'tools/formal.py',ROOT/'tools/sbt.py',ROOT/'tools/env/lock.json',ROOT/'build.sbt']
    def hashes():return {p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    before=hashes();top,assertions,covers,multiclock,resets=CASES[case]
    result=prove_block('reset_source_'+case,top,'deadhorse.lib.EmitResetSourceFormal',out,assertions,covers,
        extra=(case,),multiclock=multiclock,resets=resets,depth=32,
        cover_engines='btor btormc',negative_engines='btor btormc')
    result['source_sha256']=before
    result['scope']='Exact reset output predicate / composed slot equivalence; all later resets arbitrary. No physical timing or glitch-width claim.'
    if case=='usb-slot':
        result['production_binding']='Pending structural check: production raw predicates identical, both actual ResetRelease pairs have the same clock/raw reset, and the slot inputs bind to those releases.'
    if case.startswith('bootstrap'):
        result['abstraction']='One arbitrary selected-clock edge stream for the actual common-clock counter/lock/stable state. No source-clock relationship, elapsed-time or clock-mux quality claim; all asynchronous reset and qualification inputs remain arbitrary.'
    if hashes()!=before:result.update(status='failed',error='Sources changed during proof')
    result['artifact_sha256']={p.relative_to(out).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                              for p in out.rglob('*') if p.is_file() and p!=out/'result.json'}
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result['status']=='pass'

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--case',choices=CASES,required=True);p.add_argument('--output',required=True)
    a=p.parse_args();sys.exit(0 if main(a.case,a.output) else 1)
