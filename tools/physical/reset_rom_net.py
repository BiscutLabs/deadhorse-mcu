"""Read-only STA for the single boot-ROM data net protected during T44 repair."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import time

import librelane

from scan_libraries import authenticate

ROOT = Path(__file__).resolve().parents[2]
PLACEMENT = "be1f994dec0f3d8ed695bd05cef889894c66c9adc59ba02dd54d88b9bfdc8822"
MAP = "61d4cf3dc8776b24c2a741ea65a17720845219e31052e00d3fc02603c034d689"
DRIVER = "i_chip_core.soc._201910_/ZN"
NET = "i_chip_core.soc._33681_"
LOAD = "i_chip_core.soc._201913_/A1"
END = "i_chip_core.soc._218810_/D"
CORNERS = {"max_ss_125C_3v00", "min_ff_n40C_3v60"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect_electrical(text):
    fields = {"slew": "ns", "fanout": "loads", "capacitance": "pF"}
    result = {}
    for name, unit in fields.items():
        pattern = (rf"^max {name}\n\s*Pin[^\n]+\n-+\n(\S+)\s+([-\d.]+)\s+"
                   r"([-\d.]+)\s+([-\d.]+)\s+\((MET|VIOLATED)\)$")
        (pin, limit, actual, slack, status), = re.findall(pattern, text, re.M)
        assert pin in ((DRIVER, LOAD) if name == "slew" else (DRIVER,))
        result[name] = dict(pin=pin, unit=unit, limit=float(limit), actual=float(actual),
                            slack=float(slack), status=status)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", required=True, type=Path,
                        help="Passed two-mode T44 clock audit, one explicit corner")
    parser.add_argument("--stage", choices=("global-placement", "post-CTS"), required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    start = time.monotonic()
    out = (ROOT / args.output).resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    inputs = {}

    def bind(path, expected=None):
        path = (ROOT / path).resolve()
        value = digest(path)
        if expected is not None and value != expected or inputs.setdefault(str(path), value) != value:
            raise ValueError(f"Hash mismatch on {path}")
        return path

    bind(__file__)
    bind(ROOT / "tools/physical/scan_libraries.py")
    bind(shutil.which("openroad"))
    audit_dir = (ROOT / args.audit).resolve()
    audit = json.loads(bind(audit_dir / "result.json").read_text())
    assert audit["status"] == "pass"
    for key, expected in audit["input_sha256"].items():
        bind(key, expected)
    for key, expected in audit["artifact_sha256"].items():
        bind(audit_dir / key, expected)
    state, = [bind(key) for key in audit["input_sha256"] if key.endswith("/state_out.json")]
    db = Path(json.loads(state.read_text())["odb"])
    if args.stage == "global-placement":
        assert digest(db) == PLACEMENT
    else:
        assert state.parent.name.endswith("-openroad-cts") and digest(db) != PLACEMENT
        stages = sorted(state.parent.parent.glob("[0-9][0-9]-*"))
        assert stages[0].name == "01-t44-romrepair" and state.parent in stages
        history = json.loads(bind(stages[0] / "state_in.json").read_text())
        bind(history["odb"], PLACEMENT)
        for stage in stages[:stages.index(state.parent) + 1]:
            assert json.loads(bind(stage / "state_in.json").read_text()) == history
            history = json.loads(bind(stage / "state_out.json").read_text())
        assert Path(history["odb"]) == db
    assert (ROOT / db).as_posix() in inputs
    mapped = bind(ROOT / "build/t44/handoff-distributed01/canonical.json", MAP)
    module = json.loads(mapped.read_text())["modules"]["DeadhorseSoc"]
    assert module["cells"]["_218810_"]["connections"]["Q"] == [
        module["netnames"]["digital.memory._rom_ext_R0_data"]["bits"][17]]
    assert module["cells"]["_201910_"]["connections"]["ZN"] == module["netnames"]["_33681_"]["bits"]
    assert module["cells"]["_201913_"]["connections"]["A1"] == module["netnames"]["_33681_"]["bits"]

    result = {}
    for mode in ("rc", "external"):
        target = out / mode
        target.mkdir()
        corner = audit["modes"][mode]["corner"]
        assert corner in CORNERS
        liblist = (audit_dir / mode / "libraries.txt").read_text().splitlines()
        for path in authenticate([Path(p) for p in liblist]):
            bind(path)
        template = (audit_dir / mode / "audit.tcl").read_text()
        marker = "read_current_sdc\n"
        assert template.count(marker) == 1
        setup = template.partition(marker)[0].replace(str(audit_dir / mode), str(target)) + marker
        common = Path(librelane.__file__).resolve().parent / "scripts/openroad/common"
        bind(common / "io.tcl", "b70a8733a2a26a0909be220d8320d78e22a13cb418a862c1ef08a70da2985fe4")
        bind(common / "set_rc.tcl", "4d338cf468b644652380158db86b35c1966a0797ed891fb24e4bfc3f9384fece")
        script = target / "rom.tcl"
        script.write_text(setup + f"""
set_global_vars
source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl
if {{[grt::have_routes]}} {{error "require placement RC"}}
estimate_parasitics -placement
set net [get_nets {{{NET}}}]
set driver [chip_pins {{{DRIVER}}}]
set load [chip_pins {{{LOAD}}}]
set end [chip_pins {{{END}}}]
set dbnet [[ord::get_db_block] findNet {{{NET}}}]
if {{[$dbnet isDoNotTouch] || [llength [$dbnet getBTerms]]}} {{error "unexpected net protection or pad"}}
set pins [lsort [lmap t [$dbnet getITerms] {{format "%s/%s" [[$t getInst] getName] [[$t getMTerm] getName]}}]]
if {{$pins ne [lsort [list {{{DRIVER}}} {{{LOAD}}}]]}} {{error "physical terminals changed: $pins"}}
set fanout [get_fanout -flat -trace_arcs all -endpoints_only -from $driver]
if {{[lmap p $fanout {{get_full_name $p}}] ne [list {{{END}}}]}} {{error "unexpected endpoint"}}
report_units
report_net -digits 6 {{{NET}}} > {{{target}/net.rpt}}
report_check_types -net {{{NET}}} -max_slew -max_capacitance -max_fanout -no_line_splits -digits 6 > {{{target}/limits.rpt}}
set f [open {{{target}/paths.tsv}} w]
foreach delay {{max min}} {{
    set paths [find_timing_paths -through $driver -to $end -path_delay $delay -sort_by_slack -group_path_count 1 -endpoint_path_count 1]
    if {{[llength $paths] != 1}} {{error "missing or ambiguous $delay path"}}
    set path [lindex $paths 0]
    set points [lreverse [lmap p [[$path path] pins] {{get_full_name $p}}]]
    set through [lsearch -exact $points {{{DRIVER}}}]
    if {{$through < 0 || [lindex $points [expr {{$through+1}}]] ne {{{LOAD}}} || [lindex $points end] ne {{{END}}}}} {{error "wrong path"}}
    puts $f [join [list $delay [$path check_role] [get_property $path slack] [get_full_name [get_property $path startpoint]] [get_full_name [get_property $path endpoint]] [join $points ,]] "\t"]
}}
close $f
puts T44_ROM_SCREEN_COMPLETE
""")
        command = ["openroad", "-exit", "-threads", "8", str(script)]
        since = time.monotonic()
        with (target / "sta.log").open("w") as stream:
            proc = subprocess.run(command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
        log = (target / "sta.log").read_text()
        assert proc.returncode == 0 and log.splitlines().count("T44_ROM_SCREEN_COMPLETE") == 1, log[-1000:]
        assert not any(line.startswith(("Error:", "[ERROR")) for line in log.splitlines())
        paths = {}
        for row in (target / "paths.tsv").read_text().splitlines():
            delay, role, slack, source, sink, pins = row.split("\t")
            assert delay not in paths and role == {"min": "hold", "max": "setup"}[delay]
            assert sink == END and source and math.isfinite(float(slack))
            paths[delay] = dict(role=role, slack_ns=float(slack), start=source, end=sink, pins=pins.split(","))
        assert set(paths) == {"max", "min"}
        assert re.search(r"^\s*time\s+1ns$", log, re.M) and re.search(r"^\s*capacitance\s+1pF$", log, re.M)
        result[mode] = dict(corner=corner, command=command, seconds=time.monotonic()-since, paths=paths,
                            electrical=collect_electrical((target/"limits.rpt").read_text()))
    assert len({m["corner"] for m in result.values()}) == 1
    assert all(digest(Path(p)) == value for p, value in inputs.items())
    receipt = dict(status="measured", stage=args.stage, scope="One ROM data net; placement-estimated RC",
                   input_sha256=inputs, seconds=time.monotonic()-start, modes=result,
                   artifact_sha256={str(p.relative_to(out)): digest(p) for p in out.rglob("*") if p.is_file()})
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print({m: {k: v["slack_ns"] for k, v in result[m]["paths"].items()} for m in result})


if __name__ == "__main__":
    main()
