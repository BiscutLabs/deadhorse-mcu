"""T19 acceptance inventory. Unresolved obligations fail closed; no timing waivers."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))


def inputs():
    paths = [ROOT/'build.sbt', ROOT/'tools/env/lock.json', ROOT/'tools/sbt.py']
    paths.append(ROOT/'hw/lib/src/test/scala/deadhorse/lib/RegisterInitializationSeed.scala')
    for name in ('hw/ip/usb','hw/vendor/usb','hw/top/stubs','hw/lib/src/main/scala','hw/regmap','tools/timing'):
        paths.extend(p for p in (ROOT/name).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    return {p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(paths))}


def command_accepted(row):
    status=row.get('child_status','pass')
    if row['name']=='timing-sie' and row.get('acceptance_required') is False:
        return (row.get('diagnostic_complete') is True and
                row['returncode']==(0 if status in ('pass','warning') else 1) and
                status in ('pass','warning','fail','blocked'))
    if row['name']=='packet-controls' and row.get('joint_qualification',{}).get('status')=='pass':
        joint=row['joint_qualification']
        expected={r+'.'+p for r in ('in','out') for p in ('capacity','read_nonempty','integrity','held_valid','held_data','progress')}
        return (row['returncode']==1 and status=='unresolved' and set(joint.get('closed_claims',[]))==expected and
                joint.get('controls')=={'in':['cover','corrupt','withheld'],'out':['cover','corrupt']})
    return row['returncode']==0 and (status=='pass' or
        (status=='warning' and row['name'] in {'timing-'+n for n in ('control','in','out','resume','engine','usb','sie')}))


def sie_diagnostic_complete(detail, sources):
    """Only a complete, freshly bound standalone measurement is optional."""
    expected={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
    certificate=detail.get('protocol_certificate',{})
    certified_sources={str(p):expected[p.relative_to(ROOT).as_posix()] for p in sources}
    classes=detail.get('classes',{})
    def finite(value):
        return type(value) in (int,float) and math.isfinite(value)
    def path(row,number):
        return (isinstance(row,dict) and finite(row.get(number)) and
                all(isinstance(row.get(k),str) and row[k] for k in ('start','end')))
    def checks(rows):
        return isinstance(rows,list) and all(path(r,'slack_ns') and isinstance(r.get('check'),str) and r['check'] for r in rows)
    electrical=detail.get('electrical')
    physical=(isinstance(electrical,dict) and
        type(electrical.get('max_capacitance_and_slew_violations')) is int and
        electrical['max_capacitance_and_slew_violations']>=0 and
        bool(detail.get('hold_reset_checks')) and checks(detail.get('hold_reset_checks')) and
        checks(detail.get('hold_reset_violations')) and checks(detail.get('clock_gate_checks')) and
        finite(detail.get('area_um2')) and detail['area_um2']>0)
    if not isinstance(classes,dict) or not isinstance(certificate,dict):return False
    return bool(expected and detail.get('top')=='UsbSieTiming' and detail.get('role')=='production' and
        detail.get('operating_point')=='usb-48mhz' and detail.get('source_sha256')==expected and
        certificate.get('status')=='pass' and certificate.get('top')=='UsbSieTiming' and
        certificate.get('sources')==certified_sources and
        {'CC','CC_reset','CF','FC','FF','CP','FP','IR','RO','IO','RG','IG'}<=classes.keys() and
        all(path(classes[k],'delay_ns') for k in ('CC','CF','FC','FF','IR','RO','IO')) and physical)


def packet_obligations(evidence):
    """A qualified inventory may close claims, never a missing/failed audit."""
    if evidence.get('status') not in ('pass','unresolved'):
        return ['Packet acceptance evidence missing or invalid: '+evidence.get('error','no qualified audit')]
    # Revalidate the complete inventory at the acceptance boundary too.
    from evidence import inventory
    rows=[*evidence.get('closed',[]),*(dict(role=k.split('.')[0],property=k.split('.')[1],kind='unresolved')
          for k in evidence.get('unresolved',[]) if isinstance(k,str) and len(k.split('.'))==2)]
    checked=inventory(rows)
    if checked['status']!=evidence['status']:
        raise ValueError('Packet evidence status contradicts assertion inventory')
    return ['Independent reset/SIE packet assertion remains unresolved: '+k for k in checked['unresolved']]


def packet_control_shape(detail,proofs):
    if proofs.get('status')!='pass' or packet_obligations(proofs):
        raise ValueError('Controls require all twelve independently audited packet claims')
    controls=fresh_packet_controls(detail)
    return dict(status='pass',controls=controls,
                closed_claims=sorted(r['role']+'.'+r['property'] for r in proofs['closed']),
                qualification='Fresh controls plus separate audited original-assertion closure; child unresolved sentinel retained, no positive solver retry')


def fresh_packet_controls(detail):
    if detail.get('status')!='unresolved' or set(detail.get('cases',{}))!={'in','out'}:
        raise ValueError('Wrong controls-only receipt')
    controls={}
    for role,variants in [('in',['cover','corrupt','withheld']),('out',['cover','corrupt'])]:
        case=detail['cases'][role]
        if case.get('status')!='unresolved' or case.get('error') or [j.get('variant') for j in case.get('jobs',[])]!=variants+['correct']:
            raise ValueError('Missing or failed packet control')
        for job in case['jobs'][:-1]:
            if (job.get('result')!=('covered' if job['variant']=='cover' else 'fault_rejected') or
                    job.get('solver_status')!=('PASS' if job['variant']=='cover' else 'FAIL')):
                raise ValueError('Unqualified packet cover/fault')
        sentinel=case['jobs'][-1]
        if (sentinel.get('result')!='unresolved' or sentinel.get('rerun') is not False or
                sentinel.get('reason')!='Triage budget stop; positive proof remains required'):
            raise ValueError('Changed no-rerun positive sentinel')
        controls[role]=variants
    return controls


def run(output,packet_triage=None,packet_evidence=None,acceptance_evidence=None,design_regression=False):
    if packet_triage and packet_evidence:raise ValueError('Choose packet triage or audited packet evidence, not both')
    output = Path(output).resolve(); output.relative_to(ROOT/'build')
    if output.exists() and any(output.iterdir()): raise ValueError('Use fresh output; preserve earlier failures')
    output.mkdir(parents=True)
    before = inputs(); started = time.monotonic()
    receipt = dict(status='running', task='T19', commands=[], timing={}, source_sha256=before,
        commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        unresolved=['Complete wrapper clock-domain timing has not yet been qualified'],
        qualification_limits=['No physical pad/ESD/VBUS, clock tolerance or board electrical qualification',
                              'Standalone peripheral; whole-chip gateway and clock-controller integration remain separate'])
    def command(name, argv, child=None, env=None):
        then=time.monotonic()
        with (output/(name+'.log')).open('w') as log:
            process=subprocess.run(list(map(str,argv)),cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=1800,env=env)
        row=dict(name=name,command=list(map(str,argv)),returncode=process.returncode,
                 seconds=time.monotonic()-then)
        receipt['commands'].append(row)
        if child:
            detail=json.loads(child.read_text()) if child.exists() else dict(status='missing')
            row['child_status']=detail.get('status');return detail
        return process.returncode
    try:
        py=sys.executable
        if design_regression:
            if packet_triage or packet_evidence:
                raise ValueError('Supply historical evidence to the separate provenance report')
            receipt.update(scope='design_regression',unresolved=[])
            receipt['requested_provenance_manifest']=str(acceptance_evidence) if acceptance_evidence else None
            acceptance_evidence=None
            receipt['qualification_limits'].extend([
                'USB timing deferred by user direction; no USB timing was measured by this regression',
                'Mapped timing-exception certificates, alias/pin classification, class constraints and timing fault controls belong to the deferred USB timing campaign',
                'Historical packet closure and sampling/physical bindings are audited in the separate evidence report'])
        manifest=None;sampling_manifest=None;physical_manifest=None;active_binding=None;evidence_hashes={}
        if acceptance_evidence:
            if packet_triage or packet_evidence:raise ValueError('Acceptance manifest already supplies packet evidence')
            from evidence import local,digest
            manifest_path=local(acceptance_evidence,True);manifest=json.loads(manifest_path.read_text())
            if set(manifest)!={'schema','packet','sampling','physical'} or manifest['schema']!=1:
                raise ValueError('Incomplete USB acceptance evidence manifest')
            packet_evidence=local(manifest['packet'],True);sampling_manifest=local(manifest['sampling'],True)
            physical_manifest=local(manifest['physical'],True)
            evidence_hashes={str(p):digest(p) for p in (manifest_path,packet_evidence,sampling_manifest,physical_manifest)}
            receipt['acceptance_manifest_sha256']=digest(manifest_path)
        command('provenance',[py,'hw/vendor/usb/prepare.py'])
        command('timing-runner-tests',[py,'-m','unittest','tools.timing.test_fanout','tools.timing.test_timing',
            'tools.timing.test_usb_async','tools.timing.test_usb_qualification'])
        command('physical-runner-tests',[py,'-m','unittest','discover','-s','tools/physical','-p','test_usb*.py'])
        command('packet-receipt-tests',[py,'-m','unittest','discover','-s','hw/ip/usb/formal','-p','test_packet_proofs.py'])
        command('packet-evidence-tests',[py,'-m','unittest','discover','-s','hw/ip/usb','-p','test_*evidence.py'])
        command('regmap',[py,'hw/regmap/regmap.py','hw/ip/usb/usb.regmap.yaml','--out',output/'regmap'])
        # The independently runnable Scala suites use this deterministic generated fixture.
        command('test-regmap',[py,'hw/regmap/regmap.py','hw/ip/usb/usb.regmap.yaml','--out','build/t19/regmap'])
        command('emit',[py,'tools/sbt.py',f'runMain deadhorse.usb.EmitUsb {output}/emit {output}/regmap/usb_regs.json'])
        command('emit-sie',[py,'tools/sbt.py',f'runMain deadhorse.usb.EmitUsbSieTiming {output}/emit/sie'])
        if sampling_manifest:
            from evidence import sampling_evidence,local,digest
            receipt['sampling']=sampling_evidence(sampling_manifest,'Usb',
                sorted((output/'emit/usb').glob('*.sv'))+sorted((output/'emit/usb').glob('*.v')))
            receipt['qualification_limits'].append('Optional partial-header/new-SETUP coincidence diagnostic remains unresolved; no original safety assertion depends on it')
            witness=local(json.loads(sampling_manifest.read_text())['witness'],True)
            active=ROOT/'build/plan03/usb-sampling-active.txt'
            active.parent.mkdir(parents=True,exist_ok=True);active.write_text(str(witness.parent))
            active_binding={str(active):digest(active)}
        if design_regression:
            # The sampling suite needs instrumented DUT models, even on a clean
            # checkout without archived proof receipts. Build them from this emission.
            command('sampling-models',[py,'hw/ip/usb/fresh_sampling.py',
                '--engine',output/'emit/engine','--output',output/'fresh-sampling'])
            if receipt['commands'][-1]['returncode']:
                raise ValueError('Failed to build current sampling models')
        if design_regression:
            from evidence import check_hashes,sampling_markers
            fixture=output/'fresh-sampling'
            model_inputs=json.loads((fixture/'result.json').read_text())
            check_hashes(model_inputs['sources'])
            check_hashes(model_inputs['fixtures'])
        command('simulation',[py,'tools/sbt.py','testOnly deadhorse.usb.*'],
                env=dict(os.environ,DEADHORSE_USB_SAMPLING_MODELS=str(output/'fresh-sampling'),
                         DEADHORSE_USB_SAMPLING_WORK=str(output/'sampling-simulation')) if design_regression else None)
        if design_regression:
            check_hashes(model_inputs['sources'])
            check_hashes(model_inputs['fixtures'])
            log=(output/'simulation.log').read_text()
            faults={n:int(v) for n,v in re.findall(r'USB_SAMPLING_FAULT ([\w-]+) violations=(\d+)',log)}
            covers=re.findall(r'USB_SAMPLING_COVER before_reset=(\d+) after_reset=(\d+) reset_release_after_traffic=1',log)
            sampling_markers(dict(faults=faults,cover_masks=[list(c) for c in covers]),log)
            if 'USB_SAMPLING_ROOT_RESET after_traffic=1 release=1' not in log or 'All tests passed.' not in log:
                raise ValueError('Missing actual sampling/reset simulation')
            used={}
            for hdl in model_inputs['fixtures']:
                run_dir=output/'sampling-simulation'/Path(hdl).parent.name
                compiled=run_dir/'primary-sources/UsbSamplingEngine.v'
                if compiled.read_bytes().rstrip(b'\n')!=Path(hdl).read_bytes().rstrip(b'\n'):
                    raise ValueError('Simulator compiled a different sampling fixture: '+str(compiled))
                used[str(compiled)]=hashlib.sha256(compiled.read_bytes()).hexdigest()
            receipt['sampling_simulation']=dict(compiled_hdl_sha256=used,faults=faults,cover_masks=covers,
                log_sha256=hashlib.sha256((output/'simulation.log').read_bytes()).hexdigest())
        command('resume-equivalence',[py,'hw/ip/usb/formal/resume_equivalence.py',
            '--after',output/'emit/resume','--output',output/'resume-equivalence'],output/'resume-equivalence/result.json')
        command('preenable-equivalence',[py,'hw/ip/usb/formal/preenable_equivalence.py',
            '--current-reset-contract',
            '--after',output/'emit','--regmap',output/'regmap/usb_regs.json',
            '--output',output/'preenable-equivalence'],output/'preenable-equivalence/result.json')
        # The user requires a triage-budget stop, never an unchanged timeout
        # retry. Consume authenticated partial proofs without rerunning solvers.
        packet_status=dict(status='unresolved',rerun=False,
            reason='Packet proof triage exhausted; no unchanged positive proof retry; original acceptance remains required')
        if packet_triage:
            prior=Path(packet_triage).resolve();prior.relative_to(ROOT/'build')
            detail=json.loads(prior.read_text())
            bound=detail.get('production_source_sha256',{})
            required={'hw/ip/usb/formal/UsbBufferFormal.scala','hw/ip/usb/formal/UsbSparsePacketMemory.scala',
                      'hw/ip/usb/src/main/scala/deadhorse/usb/UsbPacketBuffer.scala'}
            if not required<=set(bound) or any(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()!=h for p,h in bound.items()):
                raise ValueError('Missing/stale packet triage source binding')
            if not {'in_sparse','out_sparse'}<=set(detail.get('cases',{})):
                raise ValueError('Incomplete packet triage evidence')
            packet_status.update(receipt=str(prior.relative_to(ROOT)),sha256=hashlib.sha256(prior.read_bytes()).hexdigest(),cases=detail['cases'])
        if packet_evidence:
            from evidence import collect
            packet_status=collect(packet_evidence,output/'packet-evidence')
            receipt['unresolved'].extend(packet_obligations(packet_status))
        elif not design_regression:
            receipt['unresolved'].append('Packet acceptance requires an audited --packet-evidence manifest; legacy triage cannot close claims')
        else:
            packet_status=dict(status='not_audited',rerun=False,reason='Historical positive claims belong to the evidence report')
        receipt['packet_proofs']=packet_status
        formal_args=[py,'hw/ip/usb/formal/check.py','--json',output/'regmap/usb_regs.json','--output',output/'formal']
        for role in ('cadence','cadence_reset','preenable_early','preenable_late','preenable_reset','preenable_write','reset_data','reset_aware','reset_aware_early','buffer_reset','retry_boundary','resume','denied','pads','control','address'):
            formal_args+=['--case',role]
        command('formal',formal_args,output/'formal/result.json')
        controls=command('packet-controls',[py,'hw/ip/usb/formal/check.py','--json',output/'regmap/usb_regs.json',
            '--case','in','--case','out','--controls-only','--output',output/'packet-controls'],output/'packet-controls/result.json')
        if design_regression or packet_status.get('status')=='pass':
            from evidence import check_hashes
            from tools.formal import validate_job
            row=receipt['commands'][-1]
            if design_regression:
                if row['returncode']!=1 or row['child_status']!='unresolved':
                    raise ValueError('Expected the controls-only positive-job sentinel')
                row['fresh_controls']=fresh_packet_controls(controls)
            else:
                row['joint_qualification']=packet_control_shape(controls,packet_status)
            check_hashes(controls['production_source_sha256'])
            for role,case in controls['cases'].items():
                for job in case['jobs']:
                    directory=output/'packet-controls'/role
                    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (directory/'emit'/job['variant']).glob('*.sv')}
                    if not hashes or hashes!=job['source_sha256']:raise ValueError('Changed packet-control model')
                    if job['variant']!='correct':
                        validate_job(directory/job['variant'],'cover' if job['variant']=='cover' else 'negative',job['returncode'],job['solver_status'])
        command('byte-cdc',[py,'hw/lib/formal/cdc_proof.py','--width','8','--depth','2','--output',output/'cdc'],output/'cdc/result.json')
        for name,top in [('control','UsbControl'),('in','UsbInBuffer'),('out','UsbOutBuffer'),
                         ('resume','UsbResume'),('engine','UsbEngine'),('registers','UsbRegisters'),('usb','Usb'),('sie','UsbSieTiming')]:
            if design_regression:break
            sources=sorted((output/'emit'/name).glob('*.sv'))
            if name in ('engine','usb','sie'): sources += sorted((output/'emit'/name).glob('*.v'))
            if not sources: raise ValueError('Missing emission '+name)
            argv=[py,'tools/timing/check.py','--top',top,'--clock','usbClock' if name=='usb' else 'clk','--output',output/'timing'/name]
            if name!='registers': argv+=['--operating-point','usb-48mhz']
            if name in ('control','engine','usb','sie'):argv+=['--usb-cadence',output/'formal/result.json']
            if name in ('engine','usb'):argv+=['--usb-equivalence',output/'preenable-equivalence/result.json']
            if sampling_manifest and name in ('control','engine','usb'):argv+=['--usb-sampling',sampling_manifest]
            for source in sources: argv+=['--source',source]
            receipt['timing'][name]=command('timing-'+name,argv,output/'timing'/name/'result.json')
            if name=='sie':
                receipt['commands'][-1].update(acceptance_required=False,
                    disposition='diagnostic-only; integrated engine and wrapper are acceptance targets',
                    diagnostic_complete=sie_diagnostic_complete(receipt['timing'][name],sources))
        if physical_manifest:
            from physical_evidence import collect as physical_collect
            physical=physical_collect(physical_manifest,output/'emit/usb',output/'physical-evidence')
            receipt['physical_evidence']=physical
            if physical['status']=='pass' and receipt.get('sampling',{}).get('status')=='pass':
                receipt['unresolved'].remove('Complete wrapper clock-domain timing has not yet been qualified')
            receipt['qualification_limits'].extend(physical['qualification_limits'])
            evidence_hashes.update(physical['input_sha256'])
        if acceptance_evidence:
            from evidence import check_hashes
            # Re-audit the complete nested proof/artifact closure after all fresh
            # checks. No solvers run; linked receipts themselves must also match
            # the initial audit, so mutable generated evidence cannot drift.
            from evidence import collect,sampling_evidence
            final_packet=collect(packet_evidence,output/'packet-evidence-final')
            if (final_packet.get('status')!='pass' or final_packet.get('inputs')!=packet_status.get('inputs') or
                    final_packet.get('closed')!=packet_status.get('closed')):
                raise ValueError('Packet proof closure changed during acceptance')
            final_sampling=sampling_evidence(sampling_manifest,'Usb',
                sorted((output/'emit/usb').glob('*.sv'))+sorted((output/'emit/usb').glob('*.v')))
            if final_sampling!=receipt['sampling']:raise ValueError('Sampling closure changed during acceptance')
            evidence_hashes.update(final_packet['inputs']);evidence_hashes.update(final_packet['flow_sha256'])
            check_hashes(evidence_hashes)
            if active_binding:check_hashes(active_binding)
            receipt['acceptance_input_sha256']=evidence_hashes
        if inputs()!=before: raise RuntimeError('Source inputs changed during acceptance')
        passed=not receipt['unresolved'] and all(command_accepted(r) or
            (design_regression and r['name']=='packet-controls' and bool(r.get('fresh_controls')))
            for r in receipt['commands'])
        receipt['status']='pass' if passed else 'failed'
    except Exception as error:
        receipt.update(status='failed',error=str(error))
    receipt['seconds']=time.monotonic()-started
    (output/'result.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(receipt['status'].upper()+' T19 USB; inspect result.json for every unresolved obligation',flush=True)
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',required=True)
    parser.add_argument('--packet-triage',help='Exact-source unresolved packet evidence; preserves failure without repeating exhausted positive jobs')
    parser.add_argument('--packet-evidence',help='Build-local manifest of packet, SIE/wrapper and full-size simulation receipts; audited without solver retries')
    parser.add_argument('--design-regression',action='store_true',help='Run the fresh active regression; audit historical evidence separately')
    parser.add_argument('--acceptance-evidence',help='Explicit build-local packet/sampling/physical evidence manifest; absent or stale evidence cannot pass')
    args=parser.parse_args();sys.exit(0 if run(ROOT/args.output,args.packet_triage,args.packet_evidence,args.acceptance_evidence,args.design_regression)['status']=='pass' else 1)
