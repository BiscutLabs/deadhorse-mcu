"""Measure individual same-domain reset contributions obscured by aggregate worst-path selection."""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('inventory','screen','output'):
        parser.add_argument('--'+arg, type=Path, required=True)
    args = parser.parse_args()
    out = (ROOT/args.output).resolve()
    out.relative_to(ROOT/'build')
    out.mkdir(parents=True,exist_ok=False)
    hashes = {}

    def bind(path, expected=None):
        path = (ROOT/path).resolve()
        value = digest(path)
        if (expected is not None and expected != value) or hashes.setdefault(str(path),value) != value:
            raise ValueError(f'Drift in {path}')
        hashes[str(path)] = value
        return path

    start = time.monotonic()
    bind(__file__)
    inv = json.loads(bind(args.inventory).read_text())
    screen_path = bind(args.screen)
    screen = json.loads(screen_path.read_text())
    assert inv['status']=='diagnostic_source_inventory' and screen['status']=='measured_raw_not_qualified'
    for table in (screen['input_sha256'],inv['input_sha256']):
        for name, sha in table.items():
            bind(name,sha)
    assert any(screen['input_sha256'].get(name)==sha for name,sha in inv['input_sha256'].items()
               if name.endswith('/result.json')), 'Require identical mapped pin manifest'
    groups = defaultdict(list)
    for p in inv['pairs']:
        if p['category']=='same-domain':
            groups[p['start'],p['active_level']].append(p['end'])
    expected = {(source,end,role) for (source,level),ends in groups.items() for end in ends
                for role in ('recovery','removal')}
    assert len(expected)==2*inv['counts']['same-domain']
    results = {}
    for mode in ('rc','external'):
        dest = out/mode
        dest.mkdir()
        def artifact(n):
            return bind(screen_path.parent/mode/n,screen['artifact_sha256'][mode+'/'+n])
        script = artifact('reset.tcl')
        command = json.loads(artifact('process.json').read_text())['command']
        assert command == ['openroad','-exit','-threads','8',str(script)]
        marker = 'estimate_parasitics -placement\n'
        text = script.read_text()
        assert text.count(marker)==1
        commands = [text.split(marker)[0].replace(str(script.parent),str(dest))+marker,
                    f'set f [open {{{dest}/rows.tsv}} w]', f'set q [open {{{dest}/queries.tsv}} w]',
                    'puts $q "source\tdelay\tcount"',
                    'puts $f "start\tend\trole\tslack_ns"']
        for (source,active),ends in sorted(groups.items()):
            polarity = 'fall' if active else 'rise'
            commands.extend([
                f'set s [chip_pins {{{source}}}]',
                f'set e [chip_pins {{{" ".join(sorted(ends))}}}]',
                f'foreach delay {{max_{polarity} min_{polarity}}} {{',
                ' set count 0',
                ' foreach path [find_timing_paths -from $s -to $e -path_delay $delay '
                '-group_path_count [expr {2*[llength $e]}] -endpoint_path_count 1] {',
                '  puts $f "[get_full_name [get_property $path startpoint]]\t[get_full_name [get_property $path endpoint]]'
                '\t[$path check_role]\t[get_property $path slack]"','  incr count',' }',
                f' puts $q "{source}\t$delay\t$count"','}'])
        commands.extend(['close $f','close $q','puts RESET_SOURCE_SCREEN_COMPLETE'])
        tcl = dest/'screen.tcl'
        tcl.write_text('\n'.join(commands)+'\n')
        with (dest/'screen.log').open('w') as f:
            subprocess.run([*command[:-1],str(tcl)],stdout=f,stderr=subprocess.STDOUT,check=True)
        log = (dest/'screen.log').read_text().splitlines()
        assert log.count('RESET_SOURCE_SCREEN_COMPLETE')==1 and not any(l.startswith(('Error:', '[ERROR')) for l in log)
        with (dest/'rows.tsv').open() as f:
            rows = list(csv.DictReader(f,delimiter='\t'))
        with (dest/'queries.tsv').open() as f:
            queries = list(csv.DictReader(f,delimiter='\t'))
        counts = {(r['source'],r['delay']):int(r['count']) for r in queries}
        assert len(counts)==len(queries)
        assert set(counts)=={(s,delay+('fall' if active else 'rise')) for s,active in groups for delay in ('max_','min_')}
        observed = set()
        failed = []
        worst = {}
        for row in rows:
            key = row['start'],row['end'],row['role']
            assert key in expected and key not in observed, key
            observed.add(key)
            active, = [level for (s,level),es in groups.items() if s==row['start'] and row['end'] in es]
            delay = ('max_' if row['role']=='recovery' else 'min_')+('fall' if active else 'rise')
            counts[row['start'],delay] -= 1
            row['slack_ns']=float(row['slack_ns'])
            assert math.isfinite(row['slack_ns'])
            if row['slack_ns']<0:
                failed.append(row)
            if row['role'] not in worst or row['slack_ns']<worst[row['role']]['slack_ns']:
                worst[row['role']]=row
        assert rows and all(v==0 for v in counts.values())
        results[mode] = dict(observed=len(observed),unselected=sorted(expected-observed),failed=failed,worst=worst)
    assert all(digest(Path(p))==sha for p,sha in hashes.items())
    result = dict(status='measured',corner=screen['corner'],seconds=time.monotonic()-start,
                  input_sha256=hashes,results=results,
                  artifact_sha256={str(p.relative_to(out)):digest(p) for p in out.rglob('*') if p.is_file()})
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print({k:(v['observed'],len(v['unselected']),len(v['failed'])) for k,v in results.items()})


if __name__=='__main__':
    main()
