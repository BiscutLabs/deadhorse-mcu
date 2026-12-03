"""Challenge the source boundary and exercise the FPGA gate's clock phase contract."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
BOARD = ROOT / "fpga/nexys-video"
sys.path.insert(0, str(BOARD))
from verify import manifest, verify


def reject(check, reason):
    try:
        check()
    except ValueError as error:
        if reason not in str(error):
            raise
        print("Detected", reason)
        return
    raise ValueError("Missed negative control: " + reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("asic-before", "asic-after", "reference", "candidate", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    asic = manifest(args.asic_before)
    if args.asic_before.resolve() == args.asic_after.resolve() or asic != manifest(args.asic_after):
        raise ValueError("Independent production emissions differ or alias")
    (out / "asic.json").write_text(json.dumps(asic, indent=2, sort_keys=True) + "\n")
    print(f"Matched {len(asic)} ASIC emission files")
    verify(args.reference, args.candidate)
    board_copy = out / "board/nexys-video"
    shutil.copytree(BOARD, board_copy)
    with (board_copy / "top.sv").open("a") as stream:
        stream.write("\nmodule UnapprovedDesign; endmodule\n")
    reject(lambda: verify(args.reference, args.candidate, board_copy.parent), "module inventory")
    changed = out / "substitution"
    shutil.copytree(args.candidate, changed)
    with (changed / "ClockGate.sv").open("a") as stream:
        stream.write("\n// substitution\n")
    reject(lambda: verify(args.reference, changed), "Emission mismatch")

    # Feed exactly the same port-only phase oracle used on the foundry cell.
    # Production ties off test enable. The probe also exercises the leaf's CE.
    probe = out / "probe.sv"
    probe.write_text("module ClockGate(input clk_i, en_i, test_en_i, output clk_o);\n"
                     "FpgaClockGateCell cell_0(clk_i, en_i | test_en_i, clk_o);\nendmodule\n")
    subprocess.run(["iverilog-vpi", ROOT / "hw/lib/formal/clock_gate_vpi.cpp"], cwd=out, check=True)
    for name in ("gate", "ungated"):
        cell = BOARD / "cells/FpgaClockGateCell.sv"
        if name == "ungated":
            cell = out / "broken.sv"
            cell.write_text("module FpgaClockGateCell(input I, CE, output O); assign O=I; endmodule\n")
        subprocess.run(["iverilog", "-g2012", "-DSIMULATION", "-s", "ClockGate", "-o", out / name,
                        probe, cell, BOARD / "cells/simulation.sv"], check=True)
        run = subprocess.run(["vvp", "-M" + str(out), "-mclock_gate_vpi", str(out / name)],
                             text=True, capture_output=True, check=True)
        print(run.stdout.strip())
        expected = "PASS CLOCK_GATE_PHASE_MODEL transitions=512" if name == "gate" else "FAIL CLOCK_GATE_MODEL_MISMATCH at"
        if expected not in run.stdout:
            raise RuntimeError(f"Unexpected {name} result")


if __name__ == "__main__":
    main()
