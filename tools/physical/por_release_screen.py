"""Time the POR boundary on a saved OpenROAD database and check every release pin."""
import argparse
import csv
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import time

import librelane


ROOT = Path(__file__).resolve().parents[2]
OVERLAY = Path(__file__).with_name("por_release_boundary.tcl")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_rows(path, expected):
    with path.open() as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    keys = {(row["endpoint"], row["role"]) for row in rows}
    if len(rows) != len(keys) or keys != {(pin, role) for pin in expected
                                         for role in ("recovery", "removal")}:
        raise ValueError(f"Missing, duplicate or unexpected POR release check in {path}")
    if not all(math.isfinite(float(row["slack_ns"])) for row in rows):
        raise ValueError("Unmeasured POR release path")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("state", "environment", "constraints", "inventory", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--corner", choices=("max_ss_125C_3v00", "min_ff_n40C_3v60"), required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc)
    start = time.monotonic()
    odb = Path(json.loads(args.state.read_bytes())["odb"])
    sdc = args.constraints.resolve()
    with args.inventory.open() as f:
        por_rows = [r for r in csv.DictReader(f, delimiter="\t")
                    if r["start"] == "i_chip_core.soc.por/supplyReset_n"]
    expected = {r["end"] for r in por_rows}
    if len(expected) != 32 or len(por_rows) != 32 or any(r["category"] != "B" for r in por_rows):
        raise ValueError("Review changed POR endpoint inventory before applying this screen")
    scripts = Path(librelane.__file__).resolve().parent / "scripts"
    inputs = [Path(__file__), OVERLAY, args.state, args.environment, odb, sdc, args.inventory]
    hashes = {str(p.resolve()): digest(p) for p in inputs}
    script = out / "run.tcl"
    script.write_text(f'''set ::env(_TCL_ENV_IN) {{{args.environment.resolve()}}}
set ::env(SCRIPTS_DIR) {{{scripts}}}
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
set ::env(STEP_ID) PLAN06.PorReleaseCoverage
set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 0
set ::env(CURRENT_ODB) {{{odb}}}
set ::env(_SDC_IN) {{{sdc}}}
set ::env(DEFAULT_CORNER) {args.corner}
define_corners $::env(DEFAULT_CORNER)
set libraries {{}}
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
set libs [open {{{out}/libraries.txt}} w]
foreach lib [lsort -unique $libraries] {{
 puts $libs "$lib\t[lindex [exec sha256sum -- $lib] 0]"
 read_liberty -corner $::env(DEFAULT_CORNER) $lib
}}
close $libs
read_db $::env(CURRENT_ODB)
read_current_sdc
set_global_vars
source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl
if {{[grt::have_routes]}} {{error "Routed states require authenticated RCX and annotation coverage"}}
estimate_parasitics -placement
set por_net [get_nets -of_objects [get_pins {{i_chip_core.soc.por/supplyReset_n}}]]
if {{[llength $por_net] != 1}} {{error "Ambiguous POR load"}}
report_net -digits 8 [get_full_name $por_net] > {{{out}/load.txt}}
report_units
source {{{OVERLAY}}}
por_release_coverage {{{out}/normal.tsv}} 0
por_release_coverage {{{out}/bypass.tsv}} 1
puts POR_RELEASE_SCREEN_COMPLETE
''')
    command = ["openroad", "-no_init", "-threads", "4", "-exit", str(script)]
    with (out / "run.log").open("w") as log:
        subprocess.run(command, check=True, stdout=log, stderr=subprocess.STDOUT)
    log_text = (out / "run.log").read_text()
    if "POR_RELEASE_SCREEN_COMPLETE" not in log_text.splitlines():
        raise ValueError("Incomplete execution")
    slews = re.findall(r"^i_chip_core\.soc\.por/supplyReset_n \^ ([\d.]+):([\d.]+) v ",
                       log_text, flags=re.MULTILINE)
    if len(slews) != 8 or any((float(lo), float(hi)) != (0.0, 3.0) for lo, hi in slews):
        raise ValueError("Executed minimum and maximum source slew do not match the boundary")
    net = (out / "load.txt").read_text()
    load = re.findall(r"^ Total capacitance:\s*([\d.: ]+)$", net, flags=re.MULTILINE)
    if len(load) != 1 or "capacitance 1pF" not in log_text or "Number of drivers: 1" not in net:
        raise ValueError("Unknown macro drive/load or capacitance unit")
    load_pf = max(map(float, load[0].split(":")))
    if not 0 < load_pf <= 0.100:
        raise ValueError(f"POR load {load_pf} pF is outside the assumed 100 fF model")
    normal = check_rows(out / "normal.tsv", expected)
    check_rows(out / "bypass.tsv", set())
    for line in (out / "libraries.txt").read_text().splitlines():
        path, expected_hash = line.split("\t")
        hashes[path] = expected_hash
    if any(digest(Path(path)) != value for path, value in hashes.items()):
        raise ValueError("Timing inputs changed during screen")
    result = dict(status="measured_boundary_coverage", command=command, corner=args.corner,
                  started_utc=started.isoformat(), ended_utc=datetime.now(timezone.utc).isoformat(),
                  seconds=time.monotonic()-start, inputs=hashes,
                  parasitics="placement estimate",
                  source="i_chip_core.soc.por/supplyReset_n", rise_slew_ns=[0, 3],
                  source_external_load_pf=load_pf, assumed_max_load_pf=0.100,
                  normal_checks=len(normal), bypass_checks=0,
                  worst_ns={role: min(float(r["slack_ns"]) for r in normal if r["role"] == role)
                            for role in ("recovery", "removal")},
                  artifacts={p.name: digest(p) for p in out.iterdir()},
                  scope="POR output rising edge only. Phase envelope and slew are assumed. "
                        "Negative asynchronous margins are reported. Analog qualification remains open.")
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"Measured {len(normal)} POR release checks on {len(expected)} pins; bypass sensitized none")


if __name__ == "__main__":
    main()
