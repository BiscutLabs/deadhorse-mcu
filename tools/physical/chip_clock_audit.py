"""Check executed chip clock coverage and exact USB exceptions in both AON modes."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time
import librelane

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.timing.usb_qualification import applied_pairs


def sha(q):
    return hashlib.sha256(q.read_bytes()).hexdigest()


def audit_envelope(commands, source, mode, clock_source=None):
    def statements(lines, prefix):
        return [s for s in lines if s.startswith(prefix + ' ')]
    def canonical(s):
        return s.replace('chip_pins', 'get_pins').replace('[get_ports clk_PAD]', '[get_ports {clk_PAD}]')
    for kind in ('create_generated_clock', 'set_case_analysis'):
        wanted = [canonical(s) for s in statements(source.splitlines(), kind)]
        count = 2 if clock_source and kind == 'set_case_analysis' else 1
        assert len(wanted) == count and sorted(statements(commands, kind)) == sorted(wanted), kind
    roots = statements(commands, 'create_clock')
    # Exact source pins, default 50% waveform, and only one clock on clk_PAD
    # establish main's unique USB master together with the exact /6 statement.
    backup = clock_source == 'backup'
    pins = dict(usb=('ports', 'analog_PAD[0]' if backup else 'clk_PAD'), tck=('ports', 'input_PAD[3]'),
                aon=('pins', 'i_chip_core.soc.lf/clock') if mode == 'rc' else ('ports', 'input_PAD[0]'))
    if clock_source:
        pins['unselected'] = ('ports', 'clk_PAD' if backup else 'analog_PAD[0]')
        assert f'set_case_analysis {int(backup)} [get_ports {{analog_PAD[1]}}]' in commands
    assert len(roots) == len(pins)
    for name, (kind, pin) in pins.items():
        pattern = re.escape(f'create_clock -name {name} -period ') + r'\S+' + re.escape(f' [get_{kind} {{{pin}}}]')
        assert sum(bool(re.fullmatch(pattern, s)) for s in roots) == 1, name
    propagated = statements(commands, 'set_propagated_clock')
    assert len(propagated) == len(pins) + 1 and set(propagated) == {
        f'set_propagated_clock [get_clocks {{{name}}}]' for name in (*pins, 'main')}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('state', 'environment', 'constraints', 'output'):
        p.add_argument('--' + name, required=True)
    p.add_argument('--corner', choices=('max_ss_125C_3v00', 'min_ff_n40C_3v60'),
                   help='Explicit physical screen corner; otherwise retain the flow environment')
    p.add_argument('--source-tree-pin', help='Measure propagated clock edges at this preserved CTS input')
    a = p.parse_args()
    state_path, env, constraints, out = [(ROOT / getattr(a, n)).resolve()
                                       for n in ('state', 'environment', 'constraints', 'output')]
    out.relative_to(ROOT / 'build')
    out.mkdir(parents=True, exist_ok=False)
    state = json.loads(state_path.read_text())
    prior = json.loads((constraints / 'result.json').read_text())
    clock_source = prior.get('high_frequency_source')
    for name, digest in prior['artifact_sha256'].items():
        assert sha(constraints / name) == digest, name
    expected = json.loads((constraints / 'expected-clocks.json').read_text())
    scripts = Path(librelane.__file__).resolve().parent / 'scripts'
    inputs = [Path(__file__), ROOT / 'tools/timing/usb_qualification.py', state_path,
              Path(state['odb']), env, constraints / 'result.json']
    results = {}
    for mode in ('rc', 'external'):
        target = out / mode
        target.mkdir()
        sdc = constraints / (mode + '.sdc')
        inputs.append(sdc)
        # The hash-bound generated SDC contains only translated certified MCPs.
        wanted_text = '\n'.join(l.replace('chip_pins', 'get_pins') for l in sdc.read_text().splitlines()
                                if l.startswith('set_multicycle_path '))
        wanted_pairs = applied_pairs(wanted_text)
        assert wanted_pairs
        tcl = target / 'audit.tcl'
        diagnostics = ''
        endpoint_queries = ''
        if a.source_tree_pin:
            assert a.corner and re.fullmatch(r'[\w./]+', a.source_tree_pin)
            pins = [a.source_tree_pin]
            if prior.get('source_mux'):
                pins.append(prior['source_mux']+'/Z')
            diagnostics = f'''set_global_vars
source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl
if {{[grt::have_routes]}} {{error "Expected compact CTS placement RC"}}
estimate_parasitics -placement
{'' if clock_source else 'set_input_transition 0.15 [get_ports clk_PAD]'}
foreach name {{{' '.join(pins)}}} {{
 set p [chip_pins [list $name]]
 set clocks [get_property $p clocks]
 if {{[llength $clocks] != 1 || [get_full_name [lindex $clocks 0]] ne "usb"}} {{error "Wrong active clock at $name"}}
 foreach mm {{min max}} {{
  foreach edge {{rise fall}} {{
   puts "SOURCE_PATH $name $mm $edge"
   report_path -$mm -format full_clock_expanded -fields {{slew input_pin net capacitance}} -digits 6 $p $edge
  }}
 }}
 puts "SOURCE_SLEW $name"
 report_slews $p
}}
foreach check {{recovery removal max_slew max_capacitance max_fanout min_pulse_width min_period clock_gating_setup clock_gating_hold}} {{
 report_check_types -$check -violators -format end -no_line_splits -digits 6 > {target}/$check.rpt
}}
report_checks -path_group usb -path_delay min_max -format full_clock_expanded -group_path_count 10 -digits 6 > {target}/usb.rpt
'''
            # Report groups partition identical constrained paths by launch AND capture clocks.
            # Install them only after saving the executed implementation SDC.
            endpoint_queries = f'''set f [open {{{target}/register-paths.tsv}} w]
puts $f "launch\tcapture\tcategory\tcheck\trole\tendpoint\tstart\tslack_ns"
set inputs [get_ports {{input_PAD[*] bidir_PAD[*] rst_n_PAD}}]
set outputs [get_ports {{bidir_PAD[*]}}]
foreach src {{main usb aon tck}} {{
 set launch_pins [all_registers -clock $src -clock_pins]
 foreach dst {{main usb aon tck}} {{
  set group t45_${{src}}_${{dst}}
  group_path -name $group -from [get_clocks $src] -to [get_clocks $dst]
  set ends [all_registers -clock $dst -data_pins]
  if {{![llength $ends]}} {{error "Missing data capture domain $dst"}}
  foreach {{category starts targets}} [list register $launch_pins $ends input $inputs $ends output $launch_pins $outputs pad_to_pad $inputs $outputs] {{
   foreach mm {{min max}} {{
    foreach path [find_timing_paths -from $starts -to $targets -path_group $group -path_delay $mm -group_path_count [expr {{2*[llength $targets]}}] -endpoint_path_count 1] {{
     set launch [get_full_name [get_property $path startpoint_clock]]
     set capture [get_full_name [get_property $path endpoint_clock]]
     if {{$launch ne $src || $capture ne $dst}} {{error "Unexpected clock pair $launch $capture"}}
     set start [get_full_name [get_property $path startpoint]]
     set end [get_full_name [get_property $path endpoint]]
     if {{[expr {{[string first "/" $start] < 0}}] != [expr {{$category in {{input pad_to_pad}}}}] ||
          [expr {{[string first "/" $end] < 0}}] != [expr {{$category in {{output pad_to_pad}}}}]}} {{error "Unexpected endpoint category $category $start $end"}}
     puts $f "$src\t$dst\t$category\t$mm\t[$path check_role]\t$end\t$start\t[get_property $path slack]"
    }}
   }}
  }}
 }}
}}
close $f
'''
        tcl.write_text(f'''set ::env(_TCL_ENV_IN) {{{env}}}
set ::env(SCRIPTS_DIR) {{{scripts}}}
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
set ::env(STEP_ID) T38.ClockAudit
set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 0
set ::env(CURRENT_ODB) {{{state['odb']}}}
set ::env(_SDC_IN) {{{sdc}}}
{('set ::env(DEFAULT_CORNER) ' + a.corner) if a.corner else ''}
define_corners $::env(DEFAULT_CORNER)
set corner_file [open {{{target}/corner.txt}} w]
puts $corner_file $::env(DEFAULT_CORNER)
close $corner_file
set libraries [list]
foreach key {{CELL_LIBS PAD_LIBS}} {{
 dict for {{pattern paths}} $::env($key) {{
  if {{[string match $pattern $::env(DEFAULT_CORNER)]}} {{lappend libraries {{*}}$paths}}
 }}
}}
dict for {{name macro}} $::env(MACROS) {{
 dict for {{pattern paths}} [dict get $macro lib] {{
  if {{[string match $pattern $::env(DEFAULT_CORNER)]}} {{lappend libraries {{*}}$paths}}
 }}
}}
set f [open {{{target}/libraries.txt}} w]
foreach lib [lsort -unique $libraries] {{
 read_liberty -corner $::env(DEFAULT_CORNER) $lib
 puts $f $lib
}}
close $f
read_db $::env(CURRENT_ODB)
read_current_sdc
{diagnostics}
set f [open {{{target}/clocks.tsv}} w]
puts $f "pin\tclock"
foreach pin [all_registers -clock_pins] {{
 set clocks [get_property $pin clocks]
 if {{[llength $clocks] != 1}} {{error "Unclocked or ambiguous register: [get_full_name $pin]"}}
 puts $f "[get_full_name $pin]\t[get_full_name [lindex $clocks 0]]"
}}
close $f
set f [open {{{target}/periods.tsv}} w]
puts $f "clock\tperiod"
foreach clock [all_clocks] {{puts $f "[get_full_name $clock]\t[get_property $clock period]"}}
close $f
write_sdc {{{target}/applied.sdc}}
{endpoint_queries}
puts T38_CLOCK_AUDIT_COMPLETE
''')
        start = time.monotonic()
        run = subprocess.run(['openroad', '-exit', str(tcl)], cwd=ROOT,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (target / 'audit.log').write_text(run.stdout)
        assert run.returncode == 0 and 'T38_CLOCK_AUDIT_COMPLETE' in run.stdout, run.stdout[-2000:]
        assert not any(l.startswith(('[ERROR', 'Error:')) for l in run.stdout.splitlines())
        inputs.extend(Path(q) for q in (target / 'libraries.txt').read_text().splitlines())
        measured_corner = (target / 'corner.txt').read_text().strip()
        assert not a.corner or measured_corner == a.corner, 'Wrong executed corner'
        with (target / 'clocks.tsv').open() as f:
            rows = list(csv.DictReader(f, delimiter='\t'))
        actual = {r['pin']: r['clock'] for r in rows}
        assert len(rows) == len(actual) and actual == expected, 'Clock sink/domain inventory changed'
        with (target / 'periods.tsv').open() as f:
            period_rows = list(csv.DictReader(f, delimiter='\t'))
        periods = {r['clock']: float(r['period']) for r in period_rows}
        wanted_periods = dict(usb=1000 / 48, main=125, aon=31250, tck=10000)
        if clock_source:
            wanted_periods['unselected'] = 1000 / 48
        assert len(period_rows) == len(periods) and periods.keys() == wanted_periods.keys()
        assert all(math.isfinite(v) for v in periods.values())
        # OpenSTA stores time as single-precision SI seconds and prints ns.
        # Allow binary32 conversion plus six-decimal text quantization;
        # this is a serialization check, not a change to any timing limit.
        assert all(abs(periods[k] - v) <= v * 2 ** -23 + 0.0000005 for k, v in
                   wanted_periods.items())
        applied = re.sub(r'\\\r?\n\s*', ' ', (target / 'applied.sdc').read_text())
        commands = [l.strip() for l in applied.splitlines() if l.strip() and not l.strip().startswith('#')]
        allowed = {'current_design', 'create_clock', 'create_generated_clock', 'set_case_analysis',
                   'set_clock_uncertainty', 'set_clock_transition', 'set_propagated_clock',
                   'set_timing_derate', 'set_max_transition', 'set_max_fanout', 'set_load',
                   'set_input_transition', 'set_input_delay', 'set_output_delay', 'set_multicycle_path'}
        assert all(l.split()[0] in allowed for l in commands), 'Unexpected timing override'
        audit_envelope(commands, sdc.read_text(), mode, clock_source)
        for fault in ([s.replace('-divide_by 6', '-divide_by 5') for s in commands],
                      commands + ['set_case_analysis 0 [get_ports {rst_n_PAD}]'],
                      [s for s in commands if s != 'set_propagated_clock [get_clocks {main}]']):
            try:
                audit_envelope(fault, sdc.read_text(), mode, clock_source)
            except AssertionError:
                pass
            else:
                raise AssertionError('Clock-envelope fault accepted')
        pairs = applied_pairs('\n'.join(l for l in commands if l.startswith('set_multicycle_path ')))
        assert pairs == wanted_pairs, 'Executed multicycle pairs differ from certificate'
        # Collector controls, distinct from the inherited real RTL/STA faults.
        missing = dict(actual)
        missing.pop(next(iter(missing)))
        wrong = dict(actual)
        name = next(iter(wrong))
        wrong[name] = 'invalid-clock'
        assert missing != expected and wrong != expected
        changed = dict(pairs)
        key = next(iter(changed))
        changed[key] += 1
        assert changed != wanted_pairs
        results[mode] = dict(status='pass', corner=measured_corner, clock_pins=len(actual), periods_ns=periods,
                             exception_pairs=len(pairs), seconds=time.monotonic() - start,
                             collector_controls=['missing-sink', 'wrong-clock', 'wrong-multiplier',
                                                 'wrong-divider', 'extra-case-analysis', 'missing-propagated-clock'])
    result = dict(status='pass', modes=results,
        input_sha256={str(q.relative_to(ROOT)): sha(q) for q in inputs},
        artifact_sha256={str(q.relative_to(out)): sha(q) for q in out.rglob('*') if q.is_file()},
        scope='Executed clock/sink coverage and USB exception correspondence; not timing, CDC/RDC or analog signoff')
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print('PASS both AON modes: exact register clocks and executed USB exception pairs')


if __name__ == '__main__':
    main()
