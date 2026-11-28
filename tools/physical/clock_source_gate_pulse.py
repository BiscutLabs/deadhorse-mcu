"""Replay positive ICG checks and sample Liberty high/low widths on the T45 CTS screen."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
GATES = ("i_chip_core.soc.clocks.executor.gate.cell_0.cell_0",
         "i_chip_core.soc.digital.core.core_clock_gate_i.cell_0")
USB_PIN = "i_chip_core.soc.digital.subsystem.usb._6411_/CLK"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_tsv(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def replay(audit, output, mode, receipt, binary):
    stage = audit / mode
    destination = output / mode
    destination.mkdir()
    source = stage / "audit.tcl"
    if digest(source) != receipt["artifact_sha256"][mode + "/audit.tcl"]:
        raise ValueError("Changed implementation timing script")
    script = source.read_text()
    boundary = "estimate_parasitics -placement\n"
    if script.count(boundary) != 1:
        raise ValueError("Expected the placement RC screen")
    script = script.split(boundary)[0] + boundary
    for name in ("corner.txt", "libraries.txt"):
        before = str(stage / name)
        if script.count(before) != 1:
            raise ValueError(f"Missing original header output {name}")
        script = script.replace(before, str(destination / name))
    script += f'''
set f [open {{{destination}/gates.tsv}} w]
puts $f "pin\tcheck\trole\tstart\tslack_ns"
foreach gate {{{' '.join(GATES)}}} {{
 set cell [get_cells [list $gate]]
 if {{[llength $cell] != 1 || [get_property $cell ref_name] ne "gf180mcu_fd_sc_mcu7t5v0__icgtp_1"}} {{
  error "Missing integrated clock gate $gate"
 }}
 set pin [chip_pins [list $gate/E]]
 foreach check {{min_rise min_fall max_rise max_fall}} {{
  set paths [find_timing_paths -to $pin -path_delay $check -group_path_count 1]
  if {{[llength $paths] != 1}} {{error "Missing gate path $gate $check"}}
  set path [lindex $paths 0]
  puts $f "$gate/E\t$check\t[$path check_role]\t[get_full_name [get_property $path startpoint]]\t[get_property $path slack]"
 }}
}}
close $f
set selected [list {USB_PIN}]
set f [open {{{destination}/pins.tsv}} w]
puts $f "domain\tpin"
foreach domain {{usb main aon tck}} {{
 set pins {{}}
 foreach p [all_registers -clock $domain -clock_pins] {{lappend pins [get_full_name $p]}}
 if {{$domain eq "usb" && [lsearch -exact $pins {USB_PIN}] < 0}} {{error "VBUS capture clock is missing"}}
 set sample [lindex [lsort [lsearch -all -inline -glob $pins */CLK]] 0]
 if {{$sample eq ""}} {{error "Missing ordinary FF in $domain"}}
 puts $f "$domain\t$sample"
 lappend selected $sample
}}
close $f
report_pulse_width_checks -digits 6 -no_line_splits [chip_pins [lsort -unique $selected]] > {{{destination}/pulse.rpt}}
puts T45_ICG_PULSE_COMPLETE
'''
    tcl = destination / "replay.tcl"
    tcl.write_text(script)
    command = [str(binary), "-exit", str(tcl)]
    log = destination / "replay.log"
    with log.open("w") as stream:
        subprocess.run(command, cwd=ROOT, check=True, stdout=stream, stderr=subprocess.STDOUT)
    if "T45_ICG_PULSE_COMPLETE" not in log.read_text():
        raise ValueError("OpenROAD replay did not complete")
    if (destination / "corner.txt").read_text().strip() != receipt["modes"][mode]["corner"]:
        raise ValueError("Corner differs from the authenticated comparison")
    gates = load_tsv(destination / "gates.tsv")
    expected = {(gate + "/E", edge, "hold" if edge.startswith("min") else "setup")
                for gate in GATES for edge in ("min_rise", "min_fall", "max_rise", "max_fall")}
    if (len(gates) != len(expected) or {(r["pin"], r["check"], r["role"]) for r in gates} != expected
            or any(not r["start"] or not float(r["slack_ns"]) >= 0 for r in gates)):
        raise ValueError("Missing or failing gate timing check")
    domain_pins = load_tsv(destination / "pins.tsv")
    if len(domain_pins) != 4 or {r["domain"] for r in domain_pins} != {"main", "aon", "usb", "tck"}:
        raise ValueError("Incomplete clock-domain sample")
    samples = {r["pin"] for r in domain_pins} | {USB_PIN}
    widths = []
    for line in (destination / "pulse.rpt").read_text().splitlines():
        if "(MET)" not in line and "(VIOLATED)" not in line:
            continue
        row = re.fullmatch(r"\s*(\S+)\s+\((low|high)\)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+\((MET|VIOLATED)\)\s*", line)
        if not row or row[6] != "MET" or float(row[3]) <= 0 or float(row[5]) < 0:
            raise ValueError(f"Invalid or failing pulse-width row: {line}")
        widths.append(dict(pin=row[1], edge=row[2], required_ns=float(row[3]),
                           actual_ns=float(row[4]), slack_ns=float(row[5])))
    pairs = {(pin, edge) for pin in samples for edge in ("low", "high")}
    if len(widths) != len(pairs) or {(r["pin"], r["edge"]) for r in widths} != pairs:
        raise ValueError("Missing or duplicate sampled pulse check")
    return dict(command=command, gates=gates, pulse_widths=widths,
                artifact_sha256={f.name: digest(f) for f in destination.iterdir()})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--audit", type=Path, required=True, help="Completed chip_clock_audit output")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    audit, output = [(ROOT / x).resolve() for x in (args.audit, args.output)]
    for item in (audit, output):
        item.relative_to(ROOT / "build")
    base = audit / "result.json"
    receipt = json.loads(base.read_bytes())
    if receipt["status"] != "pass" or set(receipt["modes"]) != {"rc", "external"}:
        raise ValueError("Requires a completed two-mode clock audit")
    inputs = {name: h for name, h in receipt["input_sha256"].items() if not name.endswith(".py")}
    if (not any(k.endswith(".odb") for k in inputs) or not any(k.endswith(".sdc") for k in inputs)
            or any(digest(ROOT / k) != h for k, h in inputs.items())):
        raise ValueError("Timing inputs differ from the completed physical audit")
    output.mkdir(parents=True, exist_ok=False)
    binary = Path(shutil.which("openroad") or "openroad").resolve(strict=True)
    start = time.monotonic()
    result = {m: replay(audit, output, m, receipt, binary) for m in ("rc", "external")}
    report = dict(status="pass", audit_sha256=digest(base), source_sha256=digest(Path(__file__)),
                  openroad_sha256=digest(binary), command=sys.argv, seconds=time.monotonic()-start,
                  modes=result, scope="Dynamic setup/hold at both retained ICG enable pins and Liberty"
                  " high/low width at one ordinary FF per domain plus the affected USB capture.")
    (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PASS both ICG enables and all sampled high/low pulse checks in both AON modes")


if __name__ == "__main__":
    main()
