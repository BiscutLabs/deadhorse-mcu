"""Replay external board transactions through the emitted FPGA system using Verilator."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from fixture import FIXTURE

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BOARD = ROOT / "fpga/nexys-video"
PAD = ROOT / "phys/gf180-ws-1x1"
sys.path.insert(0, str(ROOT / "dv/soc/boot"))
sys.path.insert(0, str(BOARD / "bringup"))
from image import bundle, flash
from wire_protocol import replies, request
from usb_image import build


def measured(out, name, command, expected_error=None):
    command = list(map(str, command))
    start = time.monotonic()
    log = out / (name + ".log")
    with log.open("w") as stream:
        result = subprocess.run(command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
    seconds = time.monotonic() - start
    (out / (name + ".json")).write_text(json.dumps(dict(
        command=command, seconds=seconds, returncode=result.returncode), indent=2))
    print(f"{name}: {seconds:.2f}s, exit {result.returncode}", flush=True)
    if expected_error:
        if result.returncode != 1 or log.read_text().splitlines()[-1:] != [expected_error]:
            raise RuntimeError(f"Unexpected negative control: {log}")
    else:
        result.check_returncode()


def images(out):
    common = build(out / "pad-fw", PAD / "dv/pad_e2e.S")
    native = build(out / "usb-fw")
    bad = out / "corrupt.S"
    source = (BOARD / "bringup/usb_echo.S").read_text()
    write = "    sw t1, 4(s1)"
    if source.count(write) != 1:
        raise ValueError("Expected one USB firmware TX store")
    bad.write_text(source.replace(write, "    xori t1, t1, 1\n" + write))
    cases = dict(recovery=common, application=common, enumerate=common, buttons=common)
    cases["bist"] = common
    cases["bist-fault"] = common
    cases["native-usb"] = native
    cases["native-usb-fault"] = build(out / "usb-fault-fw", bad)
    modes = [("pin", 4, []), ("perfwd", 8, ["-DPERF_WD"]), ("litewd", 16, ["-DLITE_WD"]),
             ("button", 0, ["-DBUTTON"]), ("ndm", 32, [])]
    for case, cause, flags in modes:
        binaries = []
        for hart, base, arch, abi in [("perf", "0x20000000", "rv32i_zicsr", "ilp32"),
                                      ("lite", "0x30000000", "rv32e_zicsr", "ilp32e")]:
            elf = out / f"{case}-{hart}.elf"
            binary = elf.with_suffix(".bin")
            subprocess.run(["riscv64-unknown-elf-gcc", "-march=" + arch, "-mabi=" + abi,
                            "-nostdlib", "-Wl,--no-relax,-e,_start", "-Wl,-Ttext=" + base,
                            *flags, f"-DEXPECTED_CAUSE={cause}", HERE / (hart + ".S"),
                            "-o", elf], check=True)
            subprocess.run(["riscv64-unknown-elf-objcopy", "-O", "binary", elf, binary], check=True)
            binaries.append(binary.read_bytes())
        cases[case] = out / (case + ".flash")
        cases[case].write_bytes(flash({1: bundle(*binaries, start_lite=case in ("button", "litewd"))}))
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--emit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    emit, out = args.emit.resolve(), args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    fixture = out / "FpgaBoardFixture.sv"
    fixture.write_text(FIXTURE)
    files = [emit / p for p in (emit / "filelist.f").read_text().splitlines() if p]
    files.sort(key=lambda p: p.name != "dm_pkg.sv")
    files.extend([PAD / "chip_pad_feedback.sv", PAD / "chip_core.sv", BOARD / "cells/simulation.sv",
                  BOARD / "cells/FpgaClockGateCell.sv", BOARD / "top.sv", fixture, HERE / "peer.cpp"])
    cfg = out / "warnings.vlt"
    cfg.write_text('`verilator_config\n' + f'lint_off -rule CMPCONST -file "{emit}/dm_csrs.sv" '
                   '-match "Comparison is constant due to limited range*"\n')
    (out / "sources.json").write_text(json.dumps({str(p.relative_to(ROOT)):
        hashlib.sha256(p.read_bytes()).hexdigest() for p in files}, indent=2))
    cases = images(out)
    measured(out, "compile", ["verilator", "--cc", "--exe", "--build", "--assert", "--timing",
             "--timescale", "1ns/1ps", "-DENABLE_INITIAL_MEM_", "-DENABLE_INITIAL_REG_",
             "-DSIMULATION", "-DDEADHORSE_PAD_TEST", "-Dfunctional", "-j", "6", "--top-module",
             "FpgaBoardFixture", "-CFLAGS", f"-I{PAD}/dv -I{ROOT}/dv/soc/boot",
             "--Mdir", out / "obj", cfg, *files])
    host = out / "request.bin"
    host.write_bytes(request(5, 1))

    def run(case):
        faults = {"native-usb-fault": "firmware USB bulk payload mismatch",
                  "bist-fault": "destructive BIST reported a write/read mismatch"}
        scenario = "bist" if case == "bist-fault" else case
        command = [out / "obj/VFpgaBoardFixture", scenario, host, cases[case], out / "reply"]
        if case == "bist-fault":
            command.append("+bist_block_writes")
        measured(out, case, command, faults.get(case))
        if case == "bist-fault":
            witness = "address=0x20000000 expected=0x0 observed=0x13579bdf phase=1"
            if witness not in (out / "bist-fault.log").read_text():
                raise ValueError("BIST fault did not identify the seeded first row")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run, cases))
    expected = [dict(op=5, seq=1, address=0, payload=bytes.fromhex("00014448303517010000"))]
    for epoch in (0, 1):
        if replies((out / f"reply{epoch}").read_bytes()) != expected:
            raise ValueError(f"Incorrect discovery reply for epoch {epoch}")
    print("PASS FPGA board regression including USB payload and SRAM BIST fault controls")


if __name__ == "__main__":
    main()
