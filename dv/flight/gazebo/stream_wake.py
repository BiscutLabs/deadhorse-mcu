"""Qualify the additional physical radio-to-AON crossing on the streaming bench."""
import argparse
from copy import deepcopy
import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[2] / "build"
RADIO = "gazebo_hil/radioTx/shift_reg[0]"
POLARITY = "core/soc/digital/subsystem/oscillator/uartPolarity_REG_reg[1]"
WAKE = "core/soc/digital/subsystem/uartWake_monitor_1/synchronizer"
META = WAKE + "/metastable_reg"
STABLE = WAKE + "/stable_reg"
ROW = ("mmcm48", "aon", "CDC-10", RADIO + "/C", META + "/D")


def validate(timing, topology):
    if len(topology) != 2 or {r["driver"] for r in topology} != {RADIO + "/Q", POLARITY + "/Q"}:
        raise ValueError("Wrong drivers on the UART1 wake polarity cone")
    if any(r["cell"] not in {"FDCE", "FDRE"} for r in topology):
        raise ValueError("Unregistered UART1 wake input")
    roles = {"serial": (RADIO, META, "mmcm48", 20.833333),
             "polarity": (POLARITY, META, "aon", 500.0),
             "sampler": (META, STABLE, "aon", 500.0)}
    if len(timing) != 6 or {(r["purpose"],r["delay"]) for r in timing} != {
            (role, delay) for role in roles for delay in ("min", "max")}:
        raise ValueError("Missing UART1 wake path/corner")
    for row in timing:
        launch, dest, source_clock, maximum = roles[row["purpose"]]
        expected = maximum if row["delay"] == "max" else 0.0
        if ((row["launch"],row["endpoint"],row["from"],row["to"]) !=
                (launch+"/C",dest+"/D",source_clock,"aon") or
                not abs(float(row["requirement_ns"])-expected) <= .001 or
                not float(row["slack_ns"]) >= 0):
            raise ValueError("Wrong UART1 wake path, timing requirement or slack")


def run(checkpoint, out):
    out.relative_to(BUILD)
    out.mkdir(parents=True, exist_ok=False)
    def digest(p):
        with p.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    scripts = (HERE/"verify_wake.tcl", HERE/"stream_wake.py")
    def identity():
        return {"checkpoint_sha256": digest(checkpoint), "scripts": {p.name: digest(p) for p in scripts}}
    inputs = identity()
    (out/"inputs.json").write_text(json.dumps(inputs, indent=2)+"\n")
    with (out/"audit.log").open("w") as log:
        subprocess.run([shutil.which("vivado"), "-mode", "batch", "-nolog", "-nojournal",
                        "-source", str(HERE/"verify_wake.tcl"), "-tclargs", str(checkpoint)],
                       cwd=out, check=True, stdout=log, stderr=subprocess.STDOUT)
    if "PASS routed serial and polarity timing, two-stage AON wake sampling and isolated UART1 injection" not in (out/"audit.log").read_text().splitlines():
        raise ValueError("Missing final routed UART1 wake check")
    with (out/"timing.tsv").open() as f:
        timing = list(csv.DictReader(f, delimiter="\t"))
    with (out/"topology.tsv").open() as f:
        topology = list(csv.DictReader(f, delimiter="\t"))
    validate(timing, topology)
    for case, column, value in [("wrong source", "launch", "wrong/C"), ("lost setup", "slack_ns", "-0.001"),
                                ("incorrect edge grid", "requirement_ns", "40.0"),
                                ("different register on RX", "driver", "wrong/Q")]:
        t, p = deepcopy(timing), deepcopy(topology)
        (p if column == "driver" else t)[0][column] = value
        try:
            validate(t, p)
        except ValueError:
            print("Rejected negative control:", case)
        else:
            raise ValueError("Negative control unexpectedly passed: "+case)
    if identity() != inputs:
        raise ValueError("UART1 wake route or qualification changed while checking")
    (out/"covered.json").write_text(json.dumps([ROW],indent=2)+"\n")
    print("PASS exact routed UART1 RC waveform crossing")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.checkpoint.resolve(strict=True), args.output.resolve())
