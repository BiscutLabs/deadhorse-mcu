"""Shadow STA replay for individually timed, structurally bound T44 release arcs.

No production constraint is written. Check the executed constraint envelope,
every source-specific reset contribution, all unaffected reset endpoint minima,
all register-data endpoint minima and pulse/gate/electrical checks on both sides.
"""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.physical.reset_class_b import sha


def physical_source(name):
    # This is shared with the OpenDB auditor, which checks actual source cones.
    # Importing that OpenROAD-only module would require libodb inside the driver.
    if name.startswith('i_chip_core.soc.'):
        return name
    match = re.fullmatch(r'pins_(aonExtraIn|inactive_gpioIn)\[([0-2])\]', name)
    if match:
        return f'bidir_PAD[{int(match[2]) + (37 if match[1] == "aonExtraIn" else 1)}]'
    return {'externalReset_n':'rst_n_PAD','porBypass':'input_PAD[2]',
            'pins_usbVbus':'input_PAD[11]', 'analog_por_supplyReset_n':'i_chip_core.soc.por/supplyReset_n'}[name]


def selector(name, write=False):
    assert re.fullmatch(r'[A-Za-z0-9_./\[\]]+',name)
    command = ('get_pins' if write else 'chip_pins') if '/' in name else 'get_ports'
    return f'[{command} {{{name}}}]'


def exception(row, write=False):
    source = row['physical']
    assert row['active_level'] == 0 and row['end'].endswith('/RN')
    if row['category'] == 'foreign':
        origin = selector(row['launch_clock_pin'],write)+' -through '+selector(source,write)
    else:
        assert row['category']=='input' and row['start'] in ('externalReset_n','pins_usbVbus')
        origin = selector(source,write)
    return f'set_false_path -from {origin} -rise_to '+selector(row['end'],write)


def statements(text):
    text = re.sub(r'\\\n\s*',' ',text)
    return [s.strip() for s in text.splitlines() if s.strip() and not s.startswith('#')]


def table(path, fields):
    with path.open() as f:
        rows = list(csv.DictReader(f,delimiter='\t'))
    result = {tuple(r[k] for k in fields):r for r in rows}
    assert len(result)==len(rows) and result, path
    return result


def queries(pairs, path):
    grouped = defaultdict(list)
    for p in pairs:
        grouped[physical_source(p['start']),p['active_level']].append(p['end'])
    lines = [f'set out [open {{{path}}} w]',
             'puts $out "start\tend\trole\tslack"']
    for (source,active), ends in sorted(grouped.items()):
        polarity = 'fall' if active else 'rise'
        assert len(set(ends)) == len(ends)
        lines.extend([f'set s {selector(source)}',
            f'if {{[llength $s] != 1 || [get_full_name $s] ne {{{source}}}}} {{error "Ambiguous source {source}"}}',
            f'set e [chip_pins {{{" ".join(sorted(ends))}}}]',
            f'if {{[llength $e] != {len(ends)}}} {{error "Unknown sink"}}',
            f'foreach d {{max_{polarity} min_{polarity}}} {{',
            ' foreach p [find_timing_paths -from $s -to $e -path_delay $d '
            '-group_path_count [expr {2*[llength $e]}] -endpoint_path_count 1] {',
            '  puts $out "[get_full_name [get_property $p startpoint]]\t'
            '[get_full_name [get_property $p endpoint]]\t[$p check_role]\t[get_property $p slack]"',
            ' }','}'])
    lines.append('close $out')
    return '\n'.join(lines)+'\n'


def exact(ordinary, before, after, exempt):
    expected = {k: r for k,r in before.items() if k[:2] not in exempt}
    if after!=expected:
        delta = sorted(k for k in before.keys()|after.keys() if after.get(k)!=expected.get(k))
        raise ValueError(f'{ordinary} mismatch: {len(delta)}; {delta[:4]}')


def expand_false(commands):
    """OpenSTA coalesces endpoints or launch selectors when writing SDC."""
    def objects(value, allowed):
        pattern = r'\[get_(ports|pins) \{([A-Za-z0-9_./\[\]]+)\}\]'
        if value.startswith('[list ') and value.endswith(']'):
            value = value[6:-1]
        hits = list(re.finditer(pattern,value))
        if not hits or ' '.join(m[0] for m in hits)!=value or any(m[1] not in allowed for m in hits):
            raise ValueError('Unsupported selector '+value)
        return [m[2] for m in hits]

    out = []
    for cmd in commands:
        m = re.fullmatch(r'set_false_path -from (.+?)(?: -through (.+?))? -rise_to (.+)',cmd)
        if not m:
            raise ValueError('Unexpected executed exception: '+cmd[:240])
        for start in objects(m[1],{'pins','ports'}):
            for through in objects(m[2],{'pins'}) if m[2] else [None]:
                for end in objects(m[3],{'pins'}):
                    out.append((start,through or '',end))
    return Counter(out)


def envelope(before,after,intended):
    previous = statements(before)
    new = statements(after)
    additions = [c for c in new if c.startswith('set_false_path')]
    if any(c.startswith('set_false_path') for c in previous):
        raise ValueError('Unexpected pre-existing false paths')
    if [c for c in new if not c.startswith('set_false_path')] != previous:
        raise ValueError('Unrelated constraints changed')
    if expand_false(additions)!=expand_false(intended):
        raise ValueError('Executed source-to-pin false path envelope differs')


def differing_winners(tables, pol):
    """Collect each path reported for a differing endpoint in any run."""
    assert all(t.keys()==tables[0].keys() for t in tables)
    result=set()
    for key in tables[0]:
        rows=[t[key] for t in tables]
        if any(r!=rows[0] for r in rows):
            result.update((r['start'],r['end'],r['role'],pol(r)) for r in rows)
    return result


def check_winners(work, requested, prefix, command):
    """Re-query exact winners: OpenSTA can choose another near-tied launch
    in independent multi-threaded all-endpoint reports. Require every
    individually selected path and its full-precision printed slack to match.
    """
    if not requested:
        return {}
    groups=defaultdict(set)
    for src,end,role,delay in requested:
        groups[src,role,delay].add(end)
    measurements={}
    hashes={}
    for phase in ('before','after'):
        dest=work/phase
        output=dest/'winners.tsv'
        apply=f'source {{{dest}/class-b.sdc}}\n' if phase=='after' else ''
        lines=[prefix(dest),apply,f'set f [open {{{output}}} w]',
               'puts $f "start\tend\trole\tpolarity\tslack"']
        for (source,role,delay),ends in sorted(groups.items()):
            lines.extend([f'set src {selector(source)}',f'set ep [chip_pins {{{" ".join(sorted(ends))}}}]',
                f'if {{[llength $src] != 1 || [llength $ep] != {len(ends)}}} {{error "Winner selector"}}',
                f'foreach p [find_timing_paths -from $src -to $ep -path_delay {delay} '
                f'-group_path_count {2*len(ends)} -endpoint_path_count 1] {{',
                f' if {{[$p check_role] ne "{role}"}} {{continue}}',
                ' puts $f "[get_full_name [get_property $p startpoint]]\t[get_full_name [get_property $p endpoint]]'
                f'\t[$p check_role]\t{delay}\t[get_property $p slack]"','}'])
        lines+=['close $f','puts T44_WINNERS_COMPLETE']
        script=dest/'winners.tcl'
        script.write_text('\n'.join(lines)+'\n')
        cmd=[*command[:-1],str(script)]
        t=time.monotonic()
        logfile=dest/'winners.log'
        with logfile.open('w') as log:
            subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=True)
        assert 'T44_WINNERS_COMPLETE' in logfile.read_text().splitlines()
        rows=table(output,('start','end','role','polarity'))
        assert rows.keys()==requested,(requested-rows.keys(),rows.keys()-requested)
        measurements[phase]=rows
        hashes[phase]=dict(command=cmd,seconds=time.monotonic()-t)
    assert measurements['before']==measurements['after'],'Exact reset/data winner changed'
    return dict(pairs=len(requested),runs=hashes)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('binding','inventory','screen','data','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    a=parser.parse_args()
    out=a.output.resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(parents=True,exist_ok=False)
    start=time.monotonic()
    files = {}

    def read(path,expected=None):
        path=path.resolve()
        h=sha(path)
        assert expected is None or expected==h, path
        files[str(path)]=h
        return path.read_text()

    structure = json.loads(read(a.binding))
    assert structure['status']=='verified physical class B topology'
    for name,h in structure['input_sha256'].items():
        assert sha(name)==h, name
    inventory = json.loads(read(a.inventory, structure['input_sha256'][str(a.inventory.resolve())]))
    all_pairs = inventory['pairs']
    eligible = {}
    kept = {}
    for row in structure['pairs']:
        assert row['physical'] == physical_source(row['start'])
        key = row['physical'], row['end']
        if row['start'] in ('analog_por_supplyReset_n', 'porBypass'):
            kept[key] = row['start']
        else:
            eligible[key] = row
    assert len(eligible)+len(kept) == len(structure['pairs'])
    result = {}
    for short in ('ss','ff'):
        reset = a.screen/('reset-'+short)
        receipt = json.loads(read(reset/'result.json'))
        assert receipt['status']=='measured_raw_not_qualified'
        assert [h for n,h in receipt['input_sha256'].items() if n.endswith('.odb')] == [structure['odb_sha256']]
        for name,h in receipt['input_sha256'].items():
            assert sha(name)==h, name
        for mode in ('rc','external'):
            tag = short+'-'+mode
            work = out/tag
            work.mkdir()
            reset_dir=(reset/mode).resolve()
            base_script = read(reset_dir/'reset.tcl',receipt['artifact_sha256'][mode+'/reset.tcl'])
            clock_dir = a.screen/('clock-'+short)
            clock = json.loads(read(clock_dir/'result.json'))
            clock_sdc = read(clock_dir/mode/'applied.sdc',clock['artifact_sha256'][mode+'/applied.sdc'])
            data = (a.data/tag).resolve()
            data_cmd = json.loads(read(a.data/'result.json'))
            ds, = [r for r in data_cmd if (r['corner'], r['mode']) == (short,mode)]
            data_script = read(data/'data.tcl',ds['artifacts']['data.tcl'])
            marker = 'estimate_parasitics -placement\n'
            assert base_script.count(marker)==data_script.count(marker)==1
            rb,rt = base_script.split(marker)
            db,dt = data_script.split(marker)
            assert db.replace(str(data),str(reset_dir))==rb
            assert 'T44_DATA_COMPLETE' in dt and 'T44_RESET_SCREEN_COMPLETE' in rt
            command = json.loads(read(reset_dir/'process.json',receipt['artifact_sha256'][mode+'/process.json']))['command']
            assert command==['openroad','-exit','-threads','8',str(reset_dir/'reset.tcl')]
            stats = {}
            for phase in ('before','after'):
                dest=work/phase
                dest.mkdir()
                if phase=='after':
                    before = table(work/'before/contributions.tsv',('start','end','role'))
                    confirmed = set()
                    for key in eligible:
                        roles = {r for r in ('recovery','removal') if (*key,r) in before}
                        if roles:
                            assert roles=={'recovery','removal'},key
                            confirmed.add(key)
                    assert confirmed, 'No observable raw reset arcs'
                    intended=[exception(eligible[k],True) for k in sorted(confirmed)]
                    sdc=dest/'class-b.sdc'
                    sdc.write_text('\n'.join(exception(eligible[k]) for k in sorted(confirmed))+'\n')
                    apply=f'source {{{sdc}}}\n'
                else:
                    apply=''
                script=dest/'shadow.tcl'
                script.write_text(rb.replace(str(reset_dir),str(dest))+marker+apply
                    +f'write_sdc {{{dest}/effective.sdc}}\n'
                    +queries(all_pairs,dest/'contributions.tsv')
                    +dt.replace(str(data),str(dest))
                    +rt.replace(str(reset_dir),str(dest))
                    +f'report_check_types -min_pulse_width -min_period -clock_gating_setup '
                    f'-clock_gating_hold -violators -digits 6 > {{{dest}/gate-pulse.rpt}}\n'
                    +'puts T44_SHADOW_COMPLETE\n')
                cmd=[*command[:-1],str(script)]
                t=time.monotonic()
                with (dest/'sta.log').open('w') as log:
                    subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=True)
                stats[phase]=dict(command=cmd,seconds=time.monotonic()-t)
                log=(dest/'sta.log').read_text().splitlines()
                assert log.count('T44_SHADOW_COMPLETE')==1 and not any(l.startswith(
                    ('[ERROR','Error:','[WARNING STA-1554]')) for l in log)
            pre,post=work/'before',work/'after'
            envelope((pre/'effective.sdc').read_text(),(post/'effective.sdc').read_text(),intended)
            assert statements(clock_sdc)==statements((pre/'effective.sdc').read_text())
            key=('start','end','role')
            after=table(post/'contributions.tsv',key)
            exact('source-specific',before,after,confirmed)
            original = table((a.screen/('sources-'+short)/mode/'rows.tsv'),key)
            independent={(r['start'],r['end'],role) for r in all_pairs if r['category']=='same-domain'
                         for role in ('recovery','removal')}
            assert original.keys()==independent
            for k in independent:
                assert before[k]['slack'] == original[k]['slack_ns']
            expected={(physical_source(p['start']),p['end'],r) for p in all_pairs for r in ('recovery','removal')}
            assert before.keys() <= expected
            assert all(k[:2] not in kept or kept[k[:2]]!='analog_por_supplyReset_n' for k in before)
            # For each affected endpoint the aggregate minimum must be the worst
            # remaining measured contribution. All other raw and C checks survive.
            agg_key=('group','end','polarity')
            prior=table(pre/'checks.tsv',agg_key)
            current=table(post/'checks.tsv',agg_key)
            affected={end for _,end in confirmed}
            unaffected=lambda x:{k:v for k,v in x.items() if k[1] not in affected}
            reference=table(reset_dir/'checks.tsv',agg_key)
            winners=differing_winners([unaffected(t) for t in (reference,prior,current)],lambda r:r['polarity'])
            for end in affected:
                for role,pol in [('recovery','max_rise'),('removal','min_rise')]:
                    available=[float(v['slack']) for (s,e,r),v in after.items() if e==end and r==role]
                    k='raw',end,pol
                    assert bool(available) == (k in current), (k,len(available))
                    if available:
                        assert float(current[k]['slack_ns'])==min(available)
            for filename in ('timing.tsv','electrical.rpt','gate-pulse.rpt','targets.tsv'):
                if filename=='timing.tsv':
                    data_key=('selection','role','end')
                    assert sha(data/filename)==ds['artifacts'][filename]
                    winners.update(differing_winners([table(d/filename,data_key) for d in (pre,post,data)],
                                                      lambda r:{'setup':'max','hold':'min'}[r['role']]))
                else:
                    assert (pre/filename).read_bytes()==(post/filename).read_bytes(), filename
            for name in ('targets.tsv','electrical.rpt'):
                assert sha(pre/name)==receipt['artifact_sha256'][mode+'/'+name]
            rechecked=check_winners(work,winners,lambda d:rb.replace(str(reset_dir),str(d))+marker,command)
            fault=exception(next(iter(eligible.values())),True).split(' -rise_to ')[0]+' -rise_to [get_pins {wrong/RN}]'
            try:
                envelope((pre/'effective.sdc').read_text(),(post/'effective.sdc').read_text()+'\n'+fault,intended)
            except ValueError:
                pass
            else:
                raise AssertionError('Excluded non-synchronizer accepted')
            result[tag]=dict(runs=stats, timeable=len(confirmed), excluded_checks=len(before)-len(after),
                retained_contribution_checks=len(after),missing_before=sorted(expected-before.keys()),
                retained_static_strap_checks=sum(k[:2] in kept and kept[k[:2]]=='porBypass' for k in after),
                timed_events=sum((physical_source(p['start']),p['end'],r) in after for p in all_pairs
                                 if p['category']=='functional-event' for r in ('recovery','removal')),
                controls=['extra false path rejected'],data_rows=ds['rows'],alternate_winners=rechecked)
            print(tag,result[tag]['timeable'],result[tag]['excluded_checks'],flush=True)
    assert all(sha(p)==h for p,h in files.items())
    (out/'result.json').write_text(json.dumps(dict(status='pass scoped class B shadow replay',
        results=result,inputs=files,seconds=time.monotonic()-start,
        runner=sha(__file__),artifacts={str(p.relative_to(out)):sha(p) for p in out.rglob('*') if p.is_file()}),indent=2)+'\n')


if __name__=='__main__':
    main()
