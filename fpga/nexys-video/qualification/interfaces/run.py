"""Qualify the routed Nexys Video interface CDC report and write exact row receipts."""
import argparse
import copy
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
from inventory import Inventory, require
from pads import check_pads
from transport import MOD, PERIOD, check_transport

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def critical_rows(lines):
    source_clock = destination_clock = None
    for line in lines:
        if line.startswith("Source Clock: "):
            source_clock = line.removeprefix("Source Clock: ").strip()
            destination_clock = None
        elif line.startswith("Destination Clock: "):
            destination_clock = line.removeprefix("Destination Clock: ").strip()
        else:
            fields = line.split()
            if len(fields) >= 5 and fields[0].isdigit() and fields[2] == "Critical":
                require(source_clock and destination_clock and fields[1].startswith("CDC-"),
                        f"Malformed CDC report section: {line}")
                yield (source_clock, destination_clock, fields[1], fields[-2], fields[-1])


def match_rows(graph, rows):
    expected = {(s, d, rule, end) for end, (rule, clocks, d) in graph.coverage.items() for s in clocks}
    actual = set()
    covered = []
    for sc, dc, rule, start, end in rows:
        if end not in graph.coverage:
            continue
        identity = (sc, dc, rule, end)
        require(identity in expected and identity not in actual, f"Unexpected or duplicate CDC row: {identity}")
        actual.add(identity)
        q = start.removesuffix("/C") + "/Q"
        require(start.endswith("/C") and q in graph.leaves(graph.wires[end]), f"Unreviewed actual source {start}")
        kind, primitive = graph.nodes[q]
        require(kind == "REG" and primitive[1] == sc, f"Wrong actual launch clock at {start}")
        budget, slack, delay, exception = graph.timing[start, end, "max"]
        require(0 < delay <= budget <= 20.834 and slack >= 0 and "-datapath_only" in exception,
                f"No passing constrained maximum delay from {start} to {end}")
        covered.append((sc, dc, rule, start, end))
    require(actual == expected, f"Missing CDC rows: {sorted(expected - actual)}")
    return sorted(covered)


def controls(graph, rows, covered):
    def rejected(name, why, run):
        try:
            run()
        except ValueError as error:
            require(str(error).startswith(why), f"{name} failed for a different reason: {error}")
            return f"{name} detected: {error}"
        raise ValueError(f"Negative control escaped: {name}")

    def corrupt(attr, key, value, check):
        altered = copy.copy(graph)
        setattr(altered, attr, getattr(graph, attr).copy())
        getattr(altered, attr)[key] = value
        altered.coverage = {}
        check(altered, [])

    dbg = MOD + "debugWake_q/metastable_reg/D"
    fence = MOD + "debugger/transport/fence/ar/first_reg/Q"
    timed = next(k for k in graph.reset_arcs if k[1] == MOD + "usb/usbUp_r/first_reg/CLR")
    pad = MOD + "aonGpio/c/captured_reg/PRE"
    return [
        rejected("Debug wake reduced to waiting", "Unexpected cone at " + dbg,
                 lambda: corrupt("wires", dbg, MOD + "debugger/transport/waiting_reg/Q", check_transport)),
        rejected("Extra fanout on first JTAG release stage", "First-stage fanout",
                 lambda: corrupt("fanout", fence, graph.fanout[fence] | {"unexpected/D"}, check_transport)),
        rejected("USB reset overlap exceeds a local period", "Reset overlap not bounded",
                 lambda: corrupt("reset_arcs", timed, 21.0, check_transport)),
        rejected("Package event disconnected", "Unexpected pad cone",
                 lambda: corrupt("wires", pad, MOD + "aonGpio/c/ready_reg/Q", check_pads)),
        rejected("Missing report row", "Missing CDC rows",
                 lambda: match_rows(graph, [r for r in rows if r != covered[0]])),
    ]


def qualify(checkpoint, out):
    initial = sha256(checkpoint)
    files = sorted([*HERE.glob("*.py"), HERE / "inspect.tcl"])
    sources = {p.name: sha256(p) for p in files}
    vivado = shutil.which("vivado.bat" if os.name == "nt" else "vivado")
    require(vivado, "Vivado executable unavailable")
    with (out / "vivado-output.log").open("w") as log:
        subprocess.run([vivado, "-mode", "batch", "-source", str(HERE / "inspect.tcl"), "-tclargs", str(checkpoint)],
                       cwd=out, stdout=log, stderr=subprocess.STDOUT, check=True)
    graph = Inventory(out / "inventory.tsv")
    require(graph.device.lower() == "xc7a200tsbg484-1", f"Unexpected device {graph.device}")
    for name, expected in {**PERIOD, "por": 1000.0}.items():
        require(abs(graph.clocks[name] - expected) < 0.002, f"Unexpected {name} clock period {graph.clocks[name]}")
    report = []
    check_transport(graph, report)
    check_pads(graph, report)
    for i, event in enumerate(("c", "c_1", "c_2")):
        pin = MOD + "aonGpio/" + event + "/captured_reg/PRE"
        delay = max(graph.pad_arcs[f"pads[{i+1}]", pin, edge] for edge in ("rise", "fall"))
        require(delay < 20.834, f"Excess package path delay at {pin}")
        report.append(f"GPIO{i} board pad to asynchronous preset, upper bound {delay:.3f} ns")
    cdc_report = (out / "fresh-cdc.rpt").read_text()
    for field, expected in (("Design", "nexys_video_top"), ("Design State", "Routed")):
        require(re.search(rf"^\| {field}\s*:\s*{expected}\s*$", cdc_report, re.MULTILINE),
                f"Expected {field} {expected} in this checkpoint's fresh report")
    rows = list(critical_rows(cdc_report.splitlines()))
    covered = match_rows(graph, rows)
    report.extend(controls(graph, rows, covered))
    require(initial == sha256(checkpoint), "The checkpoint changed while checking it")
    require(sources == {p.name: sha256(p) for p in files}, "The interface checker changed while running")
    facts = dict(checkpoint=str(checkpoint), checkpoint_sha256=initial, source_sha256=sources,
                 part=graph.device, clock_period_ns=graph.clocks, register_release_arcs=len(graph.reset_arcs),
                 off_chip_pad_arcs=len(graph.pad_arcs), covered_rows=len(covered),
                 other_critical_rows=sorted(set(rows) - set(covered)))
    (out / "report.json").write_text(json.dumps(facts, indent=2) + "\n")
    (out / "report.txt").write_text("\n".join(report) + "\n")
    (out / "covered.json").write_text(json.dumps(covered, indent=2) + "\n")
    print(f"PASS {len(covered)} exact CDC rows across {len(graph.coverage)} receiving pins, "
          f"{len(facts['other_critical_rows'])} other critical rows require independent assessment")
    print(f"Checkpoint SHA256 {initial}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("report_directory", type=Path)
    args = parser.parse_args()
    checkpoint = args.checkpoint.resolve(strict=True)
    out = args.report_directory.resolve()
    require(out.is_relative_to(REPO / "build"), "Reports must be under the repository build directory")
    out.mkdir(parents=True, exist_ok=False)
    qualify(checkpoint, out)


if __name__ == "__main__":
    main()
