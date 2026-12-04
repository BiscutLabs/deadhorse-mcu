"""Prepare production inputs, emit twice, validate, and run isolated batch Vivado."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from verify import verify

BOARD = Path(__file__).resolve().parent
ROOT = BOARD.parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--main-sram-kib", type=int, choices=(16, 32), default=16)
    parser.add_argument("--placement-reference", type=Path, metavar="BITSTREAM",
                        help="16 KiB placement guide for a 32 KiB build (default: build/t47/production-final/nexys-video.bit)")
    args = parser.parse_args()
    if args.placement_reference and args.main_sram_kib != 32:
        parser.error("--placement-reference requires --main-sram-kib 32")
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    records = []

    def run(command, label, cwd=ROOT):
        command = list(map(str, command))
        start = time.monotonic()
        with (out / f"{label}.log").open("w") as log:
            result = subprocess.run(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
        records.append(dict(command=command, seconds=time.monotonic()-start, returncode=result.returncode))
        (out / "commands.json").write_text(json.dumps(records, indent=2))
        result.check_returncode()

    pinned = [sys.executable, "tools/env/run.py", "run", "--", "python3"]
    run(pinned + ["dv/soc/prepare_production.py"], "prepare")
    emit = "hw/runMain deadhorse.top.EmitSocFpga"
    extra_emit = ""
    extra_vivado = []
    if args.main_sram_kib == 32:
        rom_dir = (out / "rom32").relative_to(ROOT).as_posix()
        run(pinned + ["sw/boot/build_rom.py", "--main-sram-kib", "32", "--output", rom_dir], "rom32")
        rom = f"{rom_dir}/rom.hex"
        extra_emit = f" --unified-32 {rom}"
        bit = (args.placement_reference or ROOT / "build/t47/production-final/nexys-video.bit").resolve()
        if not bit.is_file():
            raise FileNotFoundError(f"Build the 16 KiB base or pass its qualified bitstream with --placement-reference: {bit}")
        run([sys.executable, BOARD / "bringup/bitfile.py", "verify", bit], "placement-reference")
        geometry = json.loads((bit.parent / "qualification/result.json").read_text())
        # The original 16 KiB releases predate the selectable geometry.
        if geometry.get("main_sram_kib", 16) != 16:
            raise ValueError("The placement reference must be a qualified 16 KiB release")
        receipt = json.loads(bit.with_suffix(".bit.json").read_text())
        guide = (ROOT / "build" / receipt["checkpoint"]).resolve(strict=True)
        extra_vivado = ["32", rom, guide]
    dirs = [(out / name).relative_to(ROOT).as_posix() for name in ("reference", "input")]
    run(pinned + ["tools/sbt.py", *(f"{emit} {directory}{extra_emit}" for directory in dirs)], "emit")
    reference, candidate = (ROOT / directory for directory in dirs)
    verify(reference, candidate)
    tool = shutil.which("vivado.bat" if os.name == "nt" else "vivado")
    if not tool:
        raise FileNotFoundError("Vivado not found in PATH")
    run([tool, "-mode", "batch", "-source", BOARD / "build.tcl",
         "-tclargs", reference, candidate, *extra_vivado], "implementation", out)


if __name__ == "__main__":
    main()
