"""Collect raw physical reset checks, without granting reset exceptions.

Every async pin is reconciled with the mapped manifest and preserved ODB.
Worst-path selection is diagnostic: an absent path is not a passing check,
and this does not qualify every possible reset source/clock contribution.
"""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import librelane

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.physical.scan_libraries import authenticate


def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def check_inventory(targets, expected):
    assert len(targets) == len(expected) and sorted(r['pin'] for r in targets) == expected, 'Missing/extra physical async pins'


def check_role(row):
    assert row['role'] in ('recovery', 'removal'), row
    assert (row['role'] == 'recovery') == row['polarity'].startswith('max'), row


def check_queries(queries, observed, limit):
    expected = {(g, q) for g in ('raw', 'C') for q in ('max_rise', 'max_fall', 'min_rise', 'min_fall')}
    counts = {(r['group'], r['polarity']): int(r['count']) for r in queries}
    assert len(queries) == len(counts) == len(expected) and set(counts) == expected
    assert all(n >= 0 and (not limit or n <= limit) for n in counts.values())
    actual = Counter((r['group'], r['polarity']) for r in observed)
    assert all(actual[k] == n for k, n in counts.items())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('audit', 'inspect', 'manifest', 'output'): p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--corner', choices=('max_ss_125C_3v00', 'min_ff_n40C_3v60'), required=True)
    p.add_argument('--ranked-limit', type=int, default=0,
                   help='Diagnostic only: cap each raw/C group query; unselected checks are not accepted')
    a = p.parse_args()
    assert a.ranked_limit >= 0
    for name in ('audit', 'inspect', 'manifest', 'output'): setattr(a, name, (ROOT / getattr(a, name)).resolve())
    out = a.output; out.relative_to(ROOT / 'build'); out.mkdir(parents=True, exist_ok=False)
    (out / 'executed-collector.py').write_bytes(Path(__file__).read_bytes())
    inputs = {}
    def record(path, expected=None):
        path = Path(path).resolve(); digest = sha(path)
        assert expected is None or digest == expected, ('Changed measurement input', str(path))
        assert str(path) not in inputs or inputs[str(path)] == digest
        inputs[str(path)] = digest
    def receipt(path):
        record(path); r = json.loads(path.read_text())
        for name, digest in r['input_sha256'].items(): record(ROOT / name, digest)
        for name, digest in r.get('artifact_sha256', {}).items(): record(path.parent / name, digest)
        return r
    audit = receipt(a.audit / 'result.json'); assert audit['status'] == 'pass'
    physical = receipt(a.inspect / 'result.json'); assert physical['graph']['status'] == 'pass'
    manifest = receipt(a.manifest); assert manifest['status'] == 'diagnostic_partial_classification'
    odbs = {n: h for n, h in physical['input_sha256'].items() if n.endswith('.odb')}
    assert len(odbs) == 1 and all(audit['input_sha256'].get(n) == h for n, h in odbs.items())
    mapped = {n: h for n, h in physical['input_sha256'].items() if n.endswith('/physical.json')}
    assert len(mapped) == 1 and all(manifest['input_sha256'].get(n) == h for n, h in mapped.items())
    executable = Path(shutil.which('openroad'))
    binary = Path('/nix/store/bccb19a0l8q7g83kdgbabr8fh6j2gf74-openroad-2026-02-17/bin/openroad')
    record(executable, '2acbf144af1ec5d4fd9dffbc46f325b032f809703ec25c465ffdf6ffe48ad4d8')
    assert str(binary).encode() in executable.read_bytes()
    record(binary, 'a58debef32b592a7f2622a42a65434c313f2d332b84dc15af4798b33db24e0b4')
    record(__file__); record(ROOT / 'tools/physical/scan_libraries.py')
    scripts = Path(librelane.__file__).resolve().parent / 'scripts'
    for name, digest in {'io.tcl': 'b70a8733a2a26a0909be220d8320d78e22a13cb418a862c1ef08a70da2985fe4',
                         'set_rc.tcl': '4d338cf468b644652380158db86b35c1966a0797ed891fb24e4bfc3f9384fece'}.items():
        record(scripts / 'openroad/common' / name, digest)
    for script in scripts.rglob('*.tcl'): record(script)
    rows = manifest['rows']; expected = sorted(rows)
    result = {}
    for mode in ('rc', 'external'):
        assert audit['modes'][mode]['corner'] == a.corner
        dest = out / mode; dest.mkdir()
        libraries = [Path(n) for n in (a.audit / mode / 'libraries.txt').read_text().splitlines()]
        for q in [*libraries, *authenticate(libraries)]: record(q)
        cell_libs = [q for q in libraries if q.name.startswith('gf180mcu_fd_sc_mcu7t5v0__')]
        suffix = '__ss_125C_3v00.lib' if a.corner.startswith('max_ss') else '__ff_n40C_3v60.lib'
        assert len(cell_libs) == 1 and cell_libs[0].name.endswith(suffix)
        full = (a.audit / mode / 'audit.tcl').read_text()
        dirs = re.findall(r'^set ::env\(SCRIPTS_DIR\) \{([^}]+)\}$', full, re.M)
        assert len(dirs) == 1 and Path(dirs[0]).resolve() == scripts, 'Audit executes a different flow script tree'
        load = full[:full.index('read_current_sdc\n') + len('read_current_sdc\n')]
        load = load.replace(str((a.audit / mode).resolve()), str(dest))
        script = dest / 'reset.tcl'
        script.write_text(load + f'''
set_global_vars
source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl
if {{[grt::have_routes]}} {{error "T44 screen requires the baseline placement RC method"}}
estimate_parasitics -placement
set targets [all_registers -async_pins]
set f [open {{{dest}/targets.tsv}} w]
puts $f "pin\tlogic"
foreach pin $targets {{puts $f "[get_full_name $pin]\t[sta::pin_sim_logic_value $pin]"}}
close $f
set f [open {{{dest}/checks.tsv}} w]
puts $f "group\tpolarity\trole\tstart\tend\tslack_ns"
set qf [open {{{dest}/queries.tsv}} w]
puts $qf "group\tpolarity\tcount"
foreach {{group selected}} [list raw $targets C [chip_pins {{{' '.join(n for n in expected if rows[n]['classification'] == 'C')}}}]] {{
foreach polarity {{max_rise max_fall min_rise min_fall}} {{
 set count 0
 foreach path [find_timing_paths -to $selected -path_delay $polarity -group_path_count {str(a.ranked_limit) if a.ranked_limit else '[expr {2*[llength $selected]}]'} -endpoint_path_count 1] {{
  puts $f "$group\t$polarity\t[$path check_role]\t[get_full_name [get_property $path startpoint]]\t[get_full_name [get_property $path endpoint]]\t[get_property $path slack]"
  incr count
 }}
 puts $qf "$group\t$polarity\t$count"
 flush $qf
 flush $f
}}
}}
close $f; close $qf
foreach delay {{max min}} {{
 puts "T44_RAW_PATHS $delay"
 report_checks -to $targets -path_delay $delay -group_path_count 5 -format full_clock_expanded -fields {{slew cap fanout}} -digits 6
 puts "T44_DISTRIBUTION_PATHS $delay"
 report_checks -to [chip_pins {{{' '.join(n for n in expected if rows[n]['classification'] == 'C')}}}] -path_delay $delay -group_path_count 5 -format full_clock_expanded -fields {{slew cap fanout}} -digits 6
}}
report_check_types -max_slew -max_capacitance -max_fanout -violators -digits 6 > {{{dest}/electrical.rpt}}
report_check_types -recovery -removal -min_pulse_width -min_period -clock_gating_setup -clock_gating_hold -violators -digits 6 > {{{dest}/controls.rpt}}
report_check_types -recovery -violators -format end -no_line_splits -digits 6 > {{{dest}/recovery-endpoints.rpt}}
report_check_types -removal -violators -format end -no_line_splits -digits 6 > {{{dest}/removal-endpoints.rpt}}
report_checks -to [all_registers -data_pins] -path_delay min_max -group_path_count 10 -format full_clock_expanded -fields {{slew cap fanout}} -digits 6 > {{{dest}/non-reset.rpt}}
check_setup -verbose > {{{dest}/coverage.rpt}}
report_parasitic_annotation -report_unannotated > {{{dest}/parasitics.rpt}}
puts T44_RESET_SCREEN_COMPLETE
''')
        command = ['openroad', '-exit', '-threads', '8', str(script)]; start = time.monotonic()
        with (dest / 'reset.log').open('w') as f: run = subprocess.run(command, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT)
        seconds = time.monotonic() - start
        (dest / 'process.json').write_text(json.dumps(dict(command=command, seconds=seconds, returncode=run.returncode), indent=2))
        log = (dest / 'reset.log').read_text()
        assert run.returncode == 0 and 'T44_RESET_SCREEN_COMPLETE' in log, log[-2000:]
        assert not any(s.startswith(('Error:', '[ERROR')) for s in log.splitlines())
        targets = list(csv.DictReader((dest / 'targets.tsv').open(), delimiter='\t'))
        check_inventory(targets, expected)
        observed = list(csv.DictReader((dest / 'checks.tsv').open(), delimiter='\t')); seen = set(); worst = {}; failed = {}
        for row in observed:
            assert row['end'] in rows and row['polarity'] in ('max_rise', 'max_fall', 'min_rise', 'min_fall')
            check_role(row)
            assert row['group'] in ('raw', 'C')
            assert row['group'] != 'C' or rows[row['end']]['classification'] == 'C'
            key = (row['group'], row['end'], row['polarity']); assert key not in seen; seen.add(key)
            row['slack_ns'] = float(row['slack_ns']); assert math.isfinite(row['slack_ns'])
            row['classification'] = rows[row['end']]['classification']
            label = row['classification'] + '.' + row['role']
            if label not in worst or row['slack_ns'] < worst[label]['slack_ns']: worst[label] = row
            if row['slack_ns'] < 0: failed.setdefault(label, set()).add(row['end'])
        assert observed
        queries = list(csv.DictReader((dest / 'queries.tsv').open(), delimiter='\t'))
        check_queries(queries, observed, a.ranked_limit)
        controls = []
        for label, fn in [('missing-async-pin', lambda: check_inventory(targets[1:], expected)),
                          ('wrong-check-role', lambda: check_role(dict(observed[0], role='hold'))),
                          ('wrong-check-polarity', lambda: check_role(dict(observed[0], polarity='min' if observed[0]['role'] == 'recovery' else 'max'))),
                          ('missing-group-query', lambda: check_queries(queries[1:], observed, a.ranked_limit))]:
            try: fn()
            except AssertionError: controls.append(label)
            else: raise AssertionError('Collector fault accepted: ' + label)
        logic = {t['pin']: t['logic'] for t in targets}
        absent = [dict(pin=n, polarity=q, logic=logic[n])
                  for n in expected for q in ('max_rise', 'max_fall', 'min_rise', 'min_fall') if ('raw', n, q) not in seen]
        (dest / 'no-selected-path.json').write_text(json.dumps(absent, indent=2))
        result[mode] = dict(seconds=seconds, targets=len(targets), observed_checks=len(observed), collector_controls=controls,
                            no_selected_path=len(absent), worst=worst, observed_failing_endpoints={k: len(v) for k, v in failed.items()})
    assert all(sha(p) == h for p, h in inputs.items()), 'Input changed during measurement'
    receipt_out = dict(status='measured_raw_not_qualified', corner=a.corner, modes=result, input_sha256=inputs,
                       selection=f'{a.ranked_limit} worst-slack paths per raw/C group and polarity; unselected endpoints unmeasured' if a.ranked_limit else 'worst path per endpoint and polarity in raw/C groups',
                       source_evidence='Manifest production_evidence_sha256 was frozen by its producer in the RTL environment; revalidate there when accepting class/source joins. This separate physical environment does not re-execute those proofs.',
                       artifact_sha256={str(p.relative_to(out)): sha(p) for p in out.rglob('*') if p.is_file()},
                       scope='Placement-estimated RC, all async pins reconciled. Worst path per endpoint/polarity only; alternate sources/clock tags unqualified. Absent paths, electrical violations and unclassified reset origins remain open. No timing exceptions added.')
    (out / 'result.json').write_text(json.dumps(receipt_out, indent=2) + '\n')
    print(json.dumps(result))


if __name__ == '__main__': main()
