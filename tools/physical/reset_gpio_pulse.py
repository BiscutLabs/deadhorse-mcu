"""Measure propagation of a board-qualified pulse to each armed GPIO SETN."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import time

import yaml
from scan_cells import groups, PREFIX

ROOT = Path(__file__).resolve().parents[2]
BOARD_WIDTH_NS = 1000  # docs/spec/plan05-integration.md, assumed at the pad
CHIP = "d9ec8ac75adde07a016b284b67c4698ab77753f9aeb991e589361673f7b73584"
CORNER = {"ss": "max_ss_125C_3v00", "ff": "min_ff_n40C_3v60"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pulse_requirement(liberty):
    text = liberty.read_text()
    assert re.search(r'time_unit\s*:\s*"?1ns"?\s*;', text)
    cell, = [b for n, b in groups(text, "cell") if n == PREFIX+"dffsnq_1"]
    pin, = [b for n, b in groups(cell, "pin") if n == "SETN"]
    scalar = float(re.search(r"min_pulse_width_low\s*:\s*([\d.]+)", pin)[1])
    max_slew = float(re.search(r"max_transition\s*:\s*([\d.]+)", pin)[1])
    conditions = {}
    for _, arc in groups(pin, "timing"):
        if not re.search(r"timing_type\s*:\s*min_pulse_width\s*;", arc):
            continue
        assert re.search(r'related_pin\s*:\s*"SETN"', arc)
        (form, body), = groups(arc, "fall_constraint")
        assert form == "scalar" and not list(groups(arc, "rise_constraint"))
        value = float(re.search(r'values\s*\(\s*"([\d.]+)"\s*\)', body)[1])
        condition = re.search(r'when\s*:\s*"([^"]+)"', arc)[1]
        assert condition not in conditions
        conditions[condition] = value
    assert set(conditions) == {"!CLK&!D", "!CLK&D", "CLK&!D", "CLK&D"}
    assert all(math.isfinite(v) and v > 0 for v in [scalar, max_slew, *conditions.values()])
    return dict(scalar_ns=scalar, when_ns=conditions, limit_ns=max(scalar, *conditions.values()),
                max_slew_ns=max_slew)


def path_rows(report, pad, endpoint, source_edge, endpoint_edge):
    """Use the difference at the two pins, removing the input-clock reference and I/O offset."""
    rows = []
    numeric = r"([-+]?\d+\.\d+)"
    for section in report.split("Startpoint:")[1:]:
        nodes = re.findall(r"^\s*"+numeric+r"\s+"+numeric+r"\s+"+numeric+
                           r"\s+([\^v])\s+(\S+)\s+\(([^)]+)\)\s*$",
                           section.split("data arrival time", 1)[0], re.M)
        if len(nodes) < 3:
            raise ValueError("Missing pad-to-capture timing trace")
        first, last = nodes[0], nodes[-1]
        assert (first[4], first[3]) == (pad, source_edge)
        assert (last[4], last[3], last[5]) == (endpoint, endpoint_edge, PREFIX+"dffsnq_1")
        assert nodes[1][5] == "gf180mcu_fd_io__bi_24t"
        assert nodes[1][4].endswith(".pad/Y")
        delay = float(last[2])-float(first[2])
        slew = float(last[0])
        assert delay > 0 and math.isfinite(delay) and slew > 0 and math.isfinite(slew)
        rows.append(dict(delay_ns=delay, endpoint_slew_ns=slew, pad_slew_ns=float(first[0]),
                         path=[(n[4], n[3]) for n in nodes]))
    if not 0 < len(rows) < 32:
        raise ValueError("Missing path or truncated group")
    return rows


def measure(width, assertion, release, requirement):
    # One conservative rounding guard for the four printed arrival values.
    minimum = width - max(row["delay_ns"] for row in assertion) + min(row["delay_ns"] for row in release) - 0.000004
    return dict(lower_bound_ns=minimum, margin_ns=minimum-requirement["limit_ns"])


def require_margin(value):
    if value["margin_ns"] < 0:
        raise ValueError("SETN pulse shorter than the library limit")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screens", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = (ROOT/args.output).resolve()
    out.relative_to(ROOT/"build")
    out.mkdir(parents=True, exist_ok=False)
    hashes = {}
    started = time.monotonic()

    def bind(filename, expected=None):
        path = (ROOT/filename).resolve()
        actual = digest(path)
        if expected is not None and actual != expected:
            raise ValueError(f"Stale input {path}")
        assert hashes.setdefault(str(path), actual) == actual
        return path

    bind(__file__)
    bind(ROOT/"tools/physical/scan_cells.py")
    bind(ROOT/"tools/timing/usb_boundary.py")
    bind(ROOT/"docs/spec/plan05-integration.md")
    bind(shutil.which("openroad"))
    pending = json.loads(bind(args.sources).read_text())
    assert pending["status"] == "diagnostic_source_inventory"
    for name, sha in pending["input_sha256"].items():
        bind(name, sha)
    pad_map = yaml.safe_load(bind("phys/gf180-ws-1x1/pad-map.yaml").read_text())
    endpoints = {}
    for row in pending["pairs"]:
        if (row["category"], row["source_domain"]) != ("functional-event", "input"):
            continue
        m = re.fullmatch(r"pins_(inactive_gpioIn|aonExtraIn)\[([0-2])\]", row["start"])
        assert m and row["active_level"] == 0 and row["clock"] == "aon"
        function = "gpio" if m[1] == "inactive_gpioIn" else "aon_extra"
        pad_index, = [i for i, _, fn, lane in pad_map["bidir"] if (fn, lane) == (function, int(m[2]))]
        assert row["end"] not in endpoints
        endpoints[row["end"]] = f"bidir_PAD[{pad_index}]"
    assert len(endpoints) == len(set(endpoints.values())) == 6
    runs = {}
    for short, corner in CORNER.items():
        folder = (ROOT/args.screens/("reset-"+short)).resolve()
        screen = json.loads(bind(folder/"result.json").read_text())
        assert screen["status"] == "measured_raw_not_qualified" and screen["corner"] == corner
        for name, sha in screen["input_sha256"].items():
            bind(name, sha)
        assert CHIP in [sha for name, sha in screen["input_sha256"].items() if name.endswith(".odb")]
        manifest, = [name for name in pending["input_sha256"] if name.endswith("/result.json")
                     and json.loads(Path(name).read_text()).get("status") == "diagnostic_partial_classification"]
        assert screen["input_sha256"][manifest] == pending["input_sha256"][manifest]
        for mode in ("rc", "external"):
            case = out/(short+"-"+mode)
            case.mkdir()
            def artifact(name):
                return bind(folder/mode/name, screen["artifact_sha256"][mode+"/"+name])
            original = artifact("reset.tcl").read_text()
            marker = "estimate_parasitics -placement\n"
            assert original.count(marker) == 1
            prelude = (original.split(marker)[0]+marker).replace(str(folder/mode), str(case))
            script = case/"paths.tcl"
            tcl = [prelude]
            for i, (endpoint, pad) in enumerate(sorted(endpoints.items())):
                tcl += [f"set pad [get_ports {{{pad}}}]", f"set end [chip_pins {{{endpoint}}}]",
                        "if {[llength $pad] != 1 || [llength $end] != 1} {error {unbound path}}"]
                for polarity in ("rise", "fall"):
                    for check, edge, delay in (("assert","fall","max"), ("release","rise","min")):
                        src = polarity if check == "assert" else {"rise":"fall","fall":"rise"}[polarity]
                        file = case/f"{i}-{polarity}-{check}.rpt"
                        tcl.append(f"report_checks -unconstrained -{src}_from $pad -{edge}_to $end "
                                   f"-path_delay {delay} -format full -fields slew -digits 6 "
                                   f"-group_path_count 32 -endpoint_path_count 32 -unique_edges_to_endpoint "
                                   f"-no_line_splits > {{{file}}}")
            script.write_text("\n".join([*tcl, "puts T44_GPIO_PULSE_COMPLETE", ""]))
            cmd = json.loads(artifact("process.json").read_text())["command"]
            assert cmd == ["openroad", "-exit", "-threads", "8", str(folder/mode/"reset.tcl")]
            cmd[-1] = str(script)
            begin = time.monotonic()
            with (case/"paths.log").open("w") as log:
                subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
            assert (case/"paths.log").read_text().splitlines().count("T44_GPIO_PULSE_COMPLETE") == 1
            assert (case/"corner.txt").read_text().strip() == corner
            libs = (case/"libraries.txt").read_text()
            assert libs == artifact("libraries.txt").read_text()
            lib, = [p for p in libs.splitlines() if "gf180mcu_fd_sc_mcu7t5v0/lib/" in p]
            pad_lib, = [p for p in libs.splitlines() if "gf180mcu_fd_io/lib/" in p]
            # Both edge delays and the board-width assumption use half-supply crossings.
            for key in (lib, pad_lib):
                text = bind(key, screen["input_sha256"][key]).read_text()
                for side in ("input", "output"):
                    for edge in ("rise", "fall"):
                        thresholds = re.findall(side+"_threshold_pct_"+edge+r"\s*:\s*([\d.]+)\s*;", text)
                        assert list(map(float,thresholds)) == [50.0]
            requirement = pulse_requirement(bind(lib, screen["input_sha256"][lib]))
            with artifact("checks.tsv").open() as stream:
                removals = {r["end"]:dict(start=r["start"], slack_ns=float(r["slack_ns"]))
                            for r in csv.DictReader(stream, delimiter="\t")
                            if r["end"] in endpoints and r["role"]=="removal" and r["group"]=="raw"}
            results = {}
            for i, (endpoint, pad) in enumerate(sorted(endpoints.items())):
                assert removals[endpoint]["start"] == pad
                results[endpoint] = {}
                for polarity, edge, opposite in (("rise","^","v"), ("fall","v","^")):
                    leading = (case/f"{i}-{polarity}-assert.rpt").read_text()
                    trailing = (case/f"{i}-{polarity}-release.rpt").read_text()
                    assertion = path_rows(leading, pad, endpoint, edge, "v")
                    release = path_rows(trailing, pad, endpoint, opposite, "^")
                    assert all(row["pad_slew_ns"] == 0.5 and row["endpoint_slew_ns"] <= requirement["max_slew_ns"]
                               for row in assertion+release)
                    # The GPIO data can travel through only one combinational path;
                    # different reference clocks can print the same path.
                    assert len({tuple(pin for pin, _ in r["path"]) for r in assertion+release}) == 1
                    value = measure(BOARD_WIDTH_NS, assertion, release, requirement)
                    require_margin(value)
                    # Fault: delay just the assertion edge enough to truncate this pulse.
                    shortened = [dict(r, delay_ns=r["delay_ns"]+value["margin_ns"]+0.25) for r in assertion]
                    try:
                        require_margin(measure(BOARD_WIDTH_NS, shortened, release, requirement))
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("Truncated pulse was accepted")
                    results[endpoint][polarity] = dict(value, assertion=assertion, release=release)
            runs[short+"/"+mode] = dict(command=cmd, seconds=time.monotonic()-begin, cells=results,
                                         requirements=requirement, retained_removal=removals)
    for name, expected in hashes.items():
        assert digest(Path(name)) == expected
    result = dict(status="measured", scope="Placement RC, released GPIO pad, armed and enabled through both edges; "
                  "no GPIO phase, live-disable, analog metastability or general reset-pulse qualification.",
                  board_width_assumed_ns=BOARD_WIDTH_NS, paths=endpoints, runs=runs, input_sha256=hashes,
                  seconds=time.monotonic()-started,
                  artifacts={str(p.relative_to(out)):digest(p) for p in out.rglob("*") if p.is_file()})
    (out/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print({k:min(p["margin_ns"] for e in v["cells"].values() for p in e.values()) for k,v in runs.items()})


if __name__ == "__main__":
    main()
