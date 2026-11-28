"""Gate a single physical traversal. Execute inside the pinned native /work environment."""
import argparse
import csv
import datetime
import fnmatch
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from plan06_round2_prepare import ROOT,load,require,save,sha
from plan06_round2_collect import collect
from plan06_round2_stage_metrics import run as measure_checkpoints

HARNESS=['tools/physical/plan06_round2_'+n for n in ('prepare.py','flow.py','collect.py','regions.py','stage_metrics.py','sta.tcl')] + [
    'tools/physical/chip.py','tools/physical/chip_power.py','tools/physical/chip_fit.py','tools/physical/por_release_boundary.tcl',
    'hw/top/reference/measurements/t44_usb_placement.py']


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def freeze_gate(tier, prepared, destination, physical_review):
    sys.path.insert(0,str(ROOT/'tools'))
    import ci_tiers
    proof=load(tier)
    require(proof['tier']=='fast' and proof['status'] in ('pass','pass_with_deferrals') and
            'design regression' in proof['scope'] and all(r['returncode']==0 for r in proof['commands']), 'Fast design gate has not passed')
    order=[n for n,_ in ci_tiers.plan('fast',ROOT/'build/plan06/fast-check',[])]
    require([r['name'] for r in proof['commands']]==order, 'Incomplete, reordered or duplicate fast design jobs')
    for child,ids in (('bus-formal',ci_tiers.BUS_FORMAL_DEFERRALS),('i2c-host',ci_tiers.I2C_FAST_DEFERRALS)):
        deferred=[(r['id'],r['status']) for r in proof['deferred'] if r['command']==child]
        require(len(deferred)==len(ids) and set(deferred)=={(k,'deferred_unproved') for k in ids},
                'Changed existing deferral inventory for '+child)
    before=proof['source_sha256']
    now=ci_tiers.snapshot()
    # CI invokes physical USB unit tests; those and their supporting libraries stay
    # in the compared set. Only separately reviewed Round 0/2 STA scripts can vary.
    allow_physical={'tools/physical/'+name for name in (
        'por_release_boundary.tcl','por_release_screen.py','strap_boundary.py',
        'strap_mode_paths.py','strap_mode_paths.tcl')}
    allow_separate=allow_physical|set(HARNESS)|{'hw/ip/usb/provenance.py','hw/ip/usb/test_design_evidence.py',
                                   'tools/physical/gpio_containment.py'}
    require(physical_review and physical_review.is_file(),'Provide independent review of the frozen Round 2 harness')
    independent=load(physical_review)
    harness={n:sha(ROOT/n) for n in HARNESS}
    require(independent['status']=='verified' and independent['prepared_sha256']==sha(prepared) and
            all(independent['source_sha256'].get(n)==v for n,v in harness.items()),'Runner/config/hook review mismatch')
    changed_checks=sorted(n for n in before.keys()|now.keys() if before.get(n)!=now.get(n))
    ignored_docs=[];reviewed={}
    for n in changed_checks:
        if n.startswith('docs/') and n.endswith('.md'):
            ignored_docs.append(n)
        elif n in now and (n in allow_separate or (n not in before and n.startswith('phys/gf180-ws-1x1/dv/routed/')
                and n in independent.get('round3_pad_bench_only',[]))):
            require(independent['status']=='verified' and independent['source_sha256'].get(n)==now[n],
                    'Independent physical review does not cover '+n)
            reviewed[n]=now[n]
        else:
            raise ValueError('Design/check input changed after the fast run: '+n)
    changed=subprocess.check_output(['git','diff','--name-only','0f4bb90','--','hw','sw','phys','build.sbt','project'],cwd=ROOT,text=True).splitlines()
    untracked=subprocess.check_output(['git','ls-files','--others','--exclude-standard','--','hw','sw','phys','project'],cwd=ROOT,text=True).splitlines()
    # Err toward a fresh mapping if a production input was added/removed.
    def fixture(p):
        return '/src/test/' in p or p.startswith('phys/gf180-ws-1x1/dv/')
    def production(p):
        if fixture(p) or p.endswith('.md'):
            return False
        return ('/src/main/' in p or p.startswith(('hw/vendor/','sw/','phys/','project/')) or
                (p.startswith('hw/') and p.endswith(('.sv','.v','.hex','.mem','.regmap.yaml'))) or
                p in ('build.sbt','hw/top/reference/soc.yaml'))
    require(not any(production(p) for p in changed+untracked),'Production changed since T45: qualify Round 1 mapping instead of reusing this input')
    require(not destination.exists(),'Gate receipt exists')
    candidate=ROOT/'build/t45/source-map01/map/result.json'
    require(sha(candidate)==load(prepared)['source_projection']['candidate_map_receipt_sha256'],'Wrong T45 source mapping')
    expected={n.split('/emit/',1)[1]:h for n,h in load(candidate)['emitted_sha256'].items()}
    tests=sorted(p for p in set(changed+untracked) if fixture(p))
    emission=None
    if tests:
        # Re-prove that the changes to the T46 verification fixture leave the
        # production product intact. This is a Chisel emission, with no synthesis.
        fresh=destination.parent/(destination.stem+'-production-emission')
        require(not fresh.exists(),'Use a fresh production emission directory')
        arg=f'hw/runMain deadhorse.top.EmitSoc {fresh.relative_to(ROOT).as_posix()} production 8'
        cmd=[sys.executable,'tools/sbt.py',arg]
        if not Path('/opt/deadhorse-env/lock.json').exists():
            cmd=[sys.executable,'tools/env/run.py','run','--','python','tools/sbt.py',arg]
        log=destination.with_suffix('.emission.log')
        started=stamp();t=time.monotonic()
        with log.open('x') as stream:
            subprocess.run(cmd,cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT,check=True)
        files=[Path(n).as_posix() for n in (fresh/'filelist.f').read_text().splitlines() if n.strip()]
        require(len(files)==len(set(files)) and set(files)==expected.keys(),'Different production emission filelist')
        require(all(sha(fresh/n)==h for n,h in expected.items()),'Fresh production bytes differ from T45')
        after=ci_tiers.snapshot()
        require(all(after.get(n)==v for n,v in now.items() if n not in ignored_docs) and
                not (after.keys()-now.keys()), 'Design/check inputs changed during emission')
        emission=dict(command=cmd,started_utc=started,ended_utc=stamp(),seconds=time.monotonic()-t,
                      directory=str(fresh),files=len(files),log_sha256=sha(log),reference=sha(candidate))
    save(destination,dict(status='fast_design_passed_same_production',tier_sha256=sha(tier),
        fast_commit=proof['commit'],source_count=len(before),prepared_sha256=sha(prepared),time=stamp(),
        later_documentation=ignored_docs,reviewed_separately=reviewed,fixture_delta=tests,emission=emission,
        harness=harness,independent_review_sha256=sha(physical_review)))


def find_final(run,tag,last):
    steps=sorted((run/'runs'/tag).glob('[0-9]*-*/state_out.json'),key=lambda p:int(p.parent.name.split('-')[0]))
    require(steps and steps[-1].parent.name.endswith(last.lower().replace('.','-')), 'Missing physical checkpoint '+last)
    return steps[-1]


def verify_restart(seed, review_path, prepared, gate, inputs, updated_sources=None):
    directory = ROOT / 'build/plan06'
    prior_token = directory / 'round2-flow-started.json'
    prior = load(prior_token)
    previous_run = Path(prior['output'])
    previous_commands = previous_run / 'commands.json'
    placement = load(previous_commands)[-1]
    require(prior['round'] == 2 and prior['prepared'] == sha(prepared) and prior['gate'] == sha(gate),
            'Restart does not match the first traversal')
    require(placement['step'] == 'place' and placement['returncode'] == 2 and
            'GPL-0305' in (previous_run/'place/flow.log').read_text(), 'Missing original placement failure')
    require(inputs != (directory / 'round2-input03') and not (inputs / 'runs').exists(),
            'Restart requires a fresh run directory')
    final_state = load(seed / 'state_out.json')
    evidence = {
        'prior_token_sha256': prior_token, 'prior_commands_sha256': previous_commands,
        'prepared_sha256': prepared, 'seed_sha256': seed / 'seed.json',
        'state_sha256': seed / 'state_out.json', 'manifest_sha256': seed / 'nonusb.json',
        'odb_sha256': Path(final_state['odb']), 'def_sha256': Path(final_state['def']),
    }
    review = load(review_path)
    require(review['status'] == 'verified_round4_restart', 'Missing independent restart review')
    for key, path in evidence.items():
        require(sha(path) == review[key], 'Restart evidence changed: ' + key)
    original = directory / 'round2-input03'
    for name, digest in load(prepared)['artifacts'].items():
        require(sha(original/name) == digest, 'Changed original prepared artifact ' + name)
    for view in ('nl','pnl','sdc','json_h'):
        require(sha(Path(final_state[view])) == review['inherited_sha256'][view], 'Changed inherited view ' + view)
    for name in [*HARNESS, 'tools/physical/plan06_round4_seed.py']:
        digest = (updated_sources['tools/physical/plan06_round2_flow.py']
                  if updated_sources and name == 'tools/physical/plan06_round2_flow.py'
                  else review['source_sha256'][name])
        require(sha(ROOT/name) == digest, 'Changed reviewed source: ' + name)


def third_checkpoint(review_path, previous_review, gate, prepared):
    directory = ROOT / 'build/plan06'
    token_path = directory / 'round4-flow-started.json'
    token = load(token_path)
    require(token['round'] == 4 and token['prepared'] == sha(prepared) and
            token['gate'] == sha(gate) and token['restart_review'] == sha(previous_review),
            'Unmatched Round 4 traversal')
    commands = Path(token['output']) / 'commands.json'
    placement = load(commands)[-1]
    require(placement['step'] == 'place' and placement['returncode'] == 2 and
            'GPL-0307' in (Path(token['output'])/'place/flow.log').read_text(), 'Missing GPL-0307 stop')
    old_place = directory/'round4-input01/runs/place'
    checkpoint = old_place/'02-odb-applydeftemplate/state_out.json'
    state = load(checkpoint)
    require(state == load(old_place/'03-openroad-globalplacement/state_in.json'),
            'Checkpoint differs from the failing step input')
    review = load(review_path)
    require(review['status'] == 'verified_third_restart' and review['expected_phi'] == '1.02',
            'Missing coefficient review')
    for key, path in [('state_sha256', checkpoint), ('commands_sha256', commands), ('prior_token_sha256', token_path)]:
        require(review[key] == sha(path), 'Changed restart evidence ' + key)
    views = {key:sha(Path(path)) for key,path in state.items() if key != 'metrics'}
    require(views == review['views_sha256'], 'Changed inherited checkpoint view')
    sources = review['source_sha256']
    require('tools/physical/plan06_round2_flow.py' in sources, 'Missing independent flow review')
    for name, digest in sources.items():
        require(sha(ROOT/name) == digest, 'Changed independently reviewed source ' + name)
    return checkpoint, sources


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--inputs',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--gate',type=Path,required=True)
    p.add_argument('--physical-review',type=Path,help='Independent reviewed hashes only if a physical-only script changed after CI')
    p.add_argument('--round4-seed',type=Path,help='Reviewed placement-only child of the failed Round 2 checkpoint')
    p.add_argument('--restart-review',type=Path,help='Independent hashes of the seeded database and restart harness')
    p.add_argument('--third-review',type=Path,help='Review of the single approved coefficient change at GlobalPlacement')
    group=p.add_mutually_exclusive_group(required=True)
    group.add_argument('--freeze-gate',type=Path,metavar='FAST_RESULT')
    group.add_argument('--execute',action='store_true')
    a=p.parse_args()
    require(bool(a.round4_seed)==bool(a.restart_review) and (not a.round4_seed or a.execute),
            'Supply both Round 4 restart arguments in execution mode')
    require(not a.third_review or a.round4_seed, 'Third traversal requires the Round 4 provenance chain')
    inputs=a.inputs.resolve();output=a.output.resolve()
    for path in (inputs,output,a.gate.resolve()):path.relative_to(ROOT/'build')
    prepared=inputs/'prepared.json'
    if a.freeze_gate:
        freeze_gate(a.freeze_gate,prepared,a.gate,a.physical_review)
        return
    require(ROOT==Path('/work'),'Use the pinned native workspace, with host storage and receipt staged')
    proof=load(a.gate); prep=load(prepared)
    require(proof['status']=='fast_design_passed_same_production' and proof['prepared_sha256']==sha(prepared),'Unmatched fast receipt')
    require(a.physical_review and sha(a.physical_review)==proof['independent_review_sha256'],'Unmatched independent review')
    checkpoint, updated_sources = (third_checkpoint(a.third_review,a.restart_review,a.gate,prepared)
                                   if a.third_review else (None, None))
    if a.round4_seed:
        verify_restart(a.round4_seed,a.restart_review,prepared,a.gate,inputs,updated_sources)
    else:
        require({n:sha(ROOT/n) for n in HARNESS}==proof['harness'],'Runner or hook changed after review/freeze')
    for f,h in prep['artifacts'].items():
        require(sha(inputs/f)==h,'Changed prepared artifact '+f)
    for exe in ('openroad','librelane','yosys'):
        require(shutil.which(exe),'Missing native executable '+exe)
    # Exclusive run token: changing output directory does not authorize a second pass.
    round_number=4 if a.round4_seed else 2
    token=ROOT/'build/plan06'/('third-flow-started.json' if checkpoint else f'round{round_number}-flow-started.json')
    output.mkdir(parents=True,exist_ok=False)
    history=[]
    flow=ROOT/'tools/physical/chip.py'; py=sys.executable
    cfg=inputs/'config.json'; started=stamp()
    env=os.environ.copy()
    def run(label,cmd):
        cmd=list(map(str,cmd))
        log=output/(label+'.log');row=dict(step=label,command=cmd,start_utc=stamp(),log=str(log))
        history.append(row);save(output/'commands.json',history);start=time.monotonic()
        with log.open('x') as stream:
            q=subprocess.run(cmd,cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT,env=env)
        row.update(returncode=q.returncode,end_utc=stamp(),seconds=time.monotonic()-start)
        save(output/'commands.json',history);q.check_returncode()
    def stage(tag,state,first,last,config=cfg):
        run(tag,[py,flow,'--config',config,'--state',state,'--from-step',first,'--to-step',last,
                 '--tag',tag,'--output',output/tag])
        return find_final(config.parent,tag,last)
    def check_group(tag,state,placed):
        cmd=['openroad','-python','-exit',ROOT/'tools/physical/plan06_round2_regions.py',
             'verify' if placed else 'attach','--state',state,'--inputs',inputs,'--output',output/tag]
        if placed:cmd+=['--manifest',(a.round4_seed or output/'groups')/'nonusb.json']
        run(tag,cmd)
        if placed and a.round4_seed:
            verify=['openroad','-python','-exit',ROOT/'tools/physical/plan06_round4_seed.py',
                'verify','--state',state,'--seed',a.round4_seed/'seed.json','--output',output/(tag+'-seed')]
            if tag=='placed-audit':
                verify.append('--before-legalization')
            run(tag+'-seed',verify)
        return output/tag/'state_out.json'
    def mode_stage(key,state,tag):
        config=load(cfg)
        sdc=str(inputs/'modes'/(key+'.sdc'))
        extra=output/(key+'.tcl')
        base=ROOT/'tools/physical/plan06_round2_sta.tcl'
        extra.write_text(f'set p06_dir {{{output/"timing"/key}}}\nset p06_classes {{{inputs/"reset-classes.tsv"}}}\nset p06_bypass {int("por-bypass" in key)}\nsource {{{base}}}\n')
        config.update(PNR_SDC_FILE=sdc,SIGNOFF_SDC_FILE=sdc,FALLBACK_SDC=sdc, STA_EXTRA_CORNER_TCL_FILE=str(extra))
        cp=inputs/(key+'-analysis.json');require(not cp.exists(),'Mode analysis config already exists');save(cp,config)
        completed=stage(tag,state,'OpenROAD.STAPostPNR','OpenROAD.STAPostPNR',cp)
        for corner in config['STA_CORNERS']:
            root=output/'timing'/key/corner
            binding=(root/'spef.tsv').read_text().strip().split('\t')
            matches=[p for pattern,p in load(state)['spef'].items() if fnmatch.fnmatchcase(corner,pattern)]
            require(len(matches)==1 and binding==[corner,str(Path(matches[0]).resolve())], 'Missing/ambiguous PVT-RC binding')
            parasitics=(root/'annotation.rpt').read_text()
            missed=[int(n) for n in re.findall(r'^Found (\d+) unannotated drivers\.',parasitics,re.M)]
            partial=[int(n) for n in re.findall(r'^Found (\d+) partially unannotated drivers\.',parasitics,re.M)]
            domains={d:set() for d in ('main','aon','usb','tck')}
            for line in (root/'register-drivers.tsv').read_text().splitlines():
                domain,pin=line.split('\t');domains[domain].add(pin)
            require(len(missed)==len(partial)==1,'Missing annotation coverage counters')
            buckets={'unannotated':[], 'partial':[]}
            bucket=None
            for line in parasitics.splitlines():
                if re.fullmatch(r'Found \d+ unannotated drivers\.',line):bucket='unannotated'
                elif re.fullmatch(r'Found \d+ partially unannotated drivers\.',line):bucket='partial'
                elif bucket and line.startswith(' '):
                    buckets[bucket].append(line.strip())
            require([len(set(s)) for s in buckets.values()]==[missed[0],partial[0]],'Annotation identities disagree with reported driver totals')
            uncovered=set(buckets['unannotated']+buckets['partial'])
            coverage={d:dict(register_outputs=len(pins),unannotated_or_partial=sorted(pins&uncovered),
                             fully_annotated=len(pins-uncovered)) for d,pins in domains.items()}
            require(all(r['fully_annotated']>0 for r in coverage.values()),'No demonstrable annotated register drivers in a clock domain')
            rows=[r.split('\t') for r in (root/'worst.tsv').read_text().splitlines()[1:]]
            require({(r[0],r[1]) for r in rows}=={(d,k) for d in ('main','aon','tck','usb') for k in ('setup','hold','recovery','removal')},'Missing routed clock/role row')
            missing=[r[:2] for r in rows if r[-1]=='unmeasured']
            by_path={}
            for line in (root/'worst-pins.tsv').read_text().splitlines():
                domain,kind,pin=line.split('\t')
                by_path.setdefault(domain+'/'+kind,set()).add(pin)
            annotated_paths={k:sorted(v&uncovered) for k,v in by_path.items()}
            raw_load=re.findall(r'^ Total capacitance:\s*([\d.: ]+)$',(root/'por-net.rpt').read_text(),re.M)
            require(len(raw_load)==1,'Missing routed POR load')
            cap=max(map(float,raw_load[0].split(':')))
            save(root/'coverage.json',dict(spef=binding[1],corner=corner,sha256=sha(Path(matches[0])),
                register_drivers=coverage,unannotated=missed[0],partial=partial[0],missing_role_rows=missing,
                path_pins_with_unannotated_drivers=annotated_paths,
                note='Path walk and global register coverage on the extracted design; macro internal timing remains model-limited.',
                por_pf=cap,por_model_applicable=0<cap<=0.100,raw_sha256=sha(root/'annotation.rpt')))
            with (root/'por-release.tsv').open() as f:
                found=[(r['endpoint'],r['role']) for r in csv.DictReader(f,delimiter='\t')]
            expected=set() if 'por-bypass' in key else {(e,role) for e in prep['por_endpoints'] for role in ('recovery','removal')}
            require(len(found)==len(expected) and set(found)==expected,'POR per-pin role coverage')
            require((root/'annotation.rpt').stat().st_size,'Missing extraction coverage')
            if corner not in ('max_ss_125C_3v00','min_ff_n40C_3v60'):continue
            with (root/'reset-class-queries.tsv').open() as f:queries=list(csv.DictReader(f,delimiter='\t'))
            wanted={'nonusb_C','usb_C','raw_B','gpio_event','bist_source_0','bist_source_1'}
            require({(r['class'],r['polarity']) for r in queries}=={(a,b) for a in wanted for b in ('min_rise','min_fall','max_rise','max_fall')},'Missed fixed-source reset query')
            with (root/'reset-class-checks.tsv').open() as f:checks=list(csv.DictReader(f,delimiter='\t'))
            require(len(checks)==sum(int(q['paths']) for q in queries),'Reset query count mismatch')
            result={}
            for group in sorted(wanted):
                result[group]={}
                for role in ('removal','recovery'):
                    matching=[r for r in checks if r['class']==group and r['role']==role]
                    worst=min(matching,key=lambda r:float(r['slack_ns']),default=None)
                    result[group][role]=dict(worst=worst,measured_endpoints=len({r['end'] for r in matching}),
                        failing_endpoints=len({r['end'] for r in matching if float(r['slack_ns'])<0}))
            bist={}
            for i,src in enumerate(('i_chip_core.soc._235019_/Q','i_chip_core.soc._235021_/Q')):
                for sink in ('i_chip_core.soc._218983_/RN','i_chip_core.soc._218986_/RN'):
                    for role in ('removal','recovery'):
                        values=[float(r['slack_ns']) for r in checks if (r['class'],r['start'],r['end'],r['role'])==(f'bist_source_{i}',src,sink,role)]
                        bist[f'{src} -> {sink} {role}']=min(values,default=None)
            save(root/'reset-classes.json',dict(classes=result,transferred_bist_ns=bist,
                unmatched=sum(int(r['unclassified']) for r in queries),original_contributions=sha(inputs/'reset-classes.tsv'),
                limitations=['Exact runt-pulse and driver-fault requalification on extracted RC remain independent.',
                    'Unexecuted compact ODB fault controls: cross-domain release, combinational reset driver, ordinary class C exclusion.',
                    'USB paths shown for observation only. Cases without a sensitized fixed-source pair are unmeasured.']))
        return completed
    # Authentication only: Yosys reads emitted views, it does not synthesize.
    # Reject any accidental difference between the Verilog used by floorplan and
    # the gate graph that the region/strap checks consumed.
    def authenticate_mapping():
        check=output/'read-only.ys'
        check.write_text(f'read_json {inputs/"mapped.json"}\ndelete chip_top\nread_verilog {inputs/"chip_top.v"}\nhierarchy -check -top chip_top\ncheck -assert\nwrite_json {output/"verilog-readback.json"}\n')
        run('readback',['yosys','-Q','-s',check])
        gold=load(inputs/'physical.json')['modules']['chip_top']
        test=load(output/'verilog-readback.json')['modules']['chip_top']
        def names(module):
            # Net bit numbers and autogenerated escape aliases differ after parsing.
            # Connectivity is compared as full multiset of actual driver/load pins.
            from collections import defaultdict
            nets=defaultdict(set)
            def add(p,b):
                key=('constant',b) if isinstance(b,str) else ('wire',b)
                nets[key].add(p)
            masters={n:c['type'] for n,c in module['cells'].items()}
            for n,c in module['cells'].items():
                for pin,bits in c['connections'].items():
                    for k,b in enumerate(bits):add(('cell',n,pin,k),b)
            for n,p in module['ports'].items():
                for k,b in enumerate(p['bits']):add(('port',n,p['direction'],k),b)
            return masters,{(kind,v if kind=='constant' else None,frozenset(ps)) for (kind,v),ps in nets.items()}
        require(names(test)==names(gold),'Verilog does not reproduce the consumed gate graph')
        del test,gold
    if not a.round4_seed:
        authenticate_mapping()
    with token.open('x') as f:
        json.dump(dict(round=round_number,started_utc=started,prepared=sha(prepared),gate=sha(a.gate),output=str(output),
                       restart_review=sha(a.restart_review) if a.restart_review else None,
                       third_review=sha(a.third_review) if checkpoint else None),f)
    try:
        if a.round4_seed:
            groups=a.round4_seed.resolve()/'state_out.json'
        else:
            floor=stage('floor',inputs/'initial-state.json','OpenROAD.Floorplan','Odb.CheckMacroAntennaProperties')
            run('power',['openroad','-python','-exit',ROOT/'tools/physical/chip_power.py','--state',floor,'--output',output/'power'])
            pdn=stage('pdn',output/'power/state.json','Odb.SetPowerConnections','OpenROAD.GeneratePDN')
            groups=check_group('groups',pdn,False)
        first='OpenROAD.GlobalPlacementSkipIO' if a.round4_seed else 'Odb.RemovePDNObstructions'
        if checkpoint:
            placement_config=load(cfg)
            require(placement_config.get('PL_MAX_PHI_COEFFICIENT') is None,
                    'Round 4 base config already overrides the coefficient')
            placement_config['PL_MAX_PHI_COEFFICIENT']=1.02
            placement_path=inputs/'single-placement.json'
            save(placement_path,placement_config)
            gp=stage('place',checkpoint,'OpenROAD.GlobalPlacement','OpenROAD.GlobalPlacement',placement_path)
        else:
            gp=stage('place',groups,first,'OpenROAD.GlobalPlacement')
        check_group('placed-audit',gp,True)
        gr=stage('repair-cts-and-globalroute',gp,'Odb.WriteVerilogHeader','OpenROAD.GlobalRouting')
        mid=collect(inputs,output)
        require(mid['congestion'] and any('Total' in r['layers'] for r in mid['congestion'])
                and not mid['reported_overflow'],'Routing overflow, or final overflow was not reported')
        check_group('postcts-audit',gr,True)
        # The last detailed-placement and CTS databases carry geometry independent
        # of route operations. Inspect the actual inventories and die/core bounds.
        for stage_dir in gr.parent.parent.glob('[0-9]*-openroad-cts'):
            run('fit-cts',['openroad','-python','-exit',ROOT/'tools/physical/chip_fit.py','--state',stage_dir/'state_out.json','--output',output/'fit-cts'])
        # Router is configured to fail on overflow. Retain raw run state and
        # global congestion reports even when that stops this traversal early.
        try:
            rcx=stage('detailed-route-and-extract',gr,'OpenROAD.CheckAntennas','OpenROAD.RCX')
        except subprocess.CalledProcessError:
            # A deferred checker can return nonzero after every physical stage
            # actually finished. Require RCX and the detailed-route output before
            # treating this as measured findings instead of a routing failure.
            rcx=find_final(inputs,'detailed-route-and-extract','OpenROAD.RCX')
            snapshot=collect(inputs,output)
            require('detailed_route' in snapshot['flow_max_counts'] and load(rcx).get('spef')
                    and not snapshot['reported_overflow'], 'Detailed route or extraction did not complete')
        primary=mode_stage('primary-rc-normal-por-normal-boot',rcx,'routed-sta')
        state=load(primary)
        require(all(state.get(k) for k in ('odb','nl','sdf','spef')), 'Missing extracted STA or netlist product')
        for pvt in ('max_ss_125C_3v00','min_ff_n40C_3v60'):
            require(Path(state['sdf'][pvt]).is_file(),'Missing SS/FF annotated timing file')
        handoff={}
        for k in ('nl','pnl','sdf_pnl','spef','sdf','odb'):
            if not state.get(k):continue
            items=state[k] if isinstance(state[k],dict) else {'file':state[k]}
            handoff[k]={n:dict(path=v,sha256=sha(Path(v))) for n,v in items.items()}
        save(output/'routed-netlist-sdf.json',handoff)
        # All mode-specific analyses reuse the one RCX output, before DRC/LVS
        # can end the traversal. No DRC/LVS severity convention skips timing.
        for key in prep['modes']:
            if key!='primary-rc-normal-por-normal-boot':
                mode_stage(key,rcx,'sta-'+key)
        # End before the final setup/hold checker; the physical and DRC/LVS
        # artifacts remain available when a later limit is negative.
        try:
            final=stage('physical-checks',primary,'OpenROAD.IRDropReport','Checker.LVS')
        except subprocess.CalledProcessError:
            # Distinguish a checker rejecting measured violations from failure of
            # a DRC/LVS tool itself. A completed Netgen result must carry counts.
            states=list((inputs/'runs/physical-checks').glob('*-netgen-lvs/state_out.json'))
            measured=collect(inputs,output)
            require(len(states)==1 and not measured['missing_final_counts'] and any(measured['flow_max_counts'].values()),
                    'DRC/LVS did not complete; collect evidence and stop')
            final=states[0]
        save(output/'final-physical-state.json',load(final))
        gds=Path(load(final).get('gds') or '/missing')
        require(gds.is_file() and gds.stat().st_size>0,'Missing output GDS')
        save(output/'gds.json',dict(path=str(gds),bytes=gds.stat().st_size,sha256=sha(gds),state_sha256=sha(final)))
        checks=collect(inputs,output)
        require(not checks['missing_final_counts'],'Physical checks incomplete: '+str(checks['missing_final_counts']))
        pending=[]
        for item in sorted((output/'timing').glob('*/*/coverage.json')):
            c=load(item)
            if c['missing_role_rows'] or not c['por_model_applicable'] or any(c['path_pins_with_unannotated_drivers'].values()):
                pending.append(str(item))
        save(output/'result.json',dict(status='flow_completed_pending_result_review',started_utc=started,
             ended_utc=stamp(),physical_state=str(final),reported_modes=sorted(prep['modes']),timing_coverage_limits=pending,
             measured_signoff_counts=checks['flow_max_counts'],rule_evidence=str(output/'physical-stages.json'),
             nonzero_counts_without_rule_breakdown=checks['nonzero_counts_without_rule_breakdown'],
             review='Group nonzero counts by root cause before any physical change. No automatic retry.'))
    finally:
        collect(inputs,output)
        measure_checkpoints(inputs,output)


if __name__=='__main__':
    main()
