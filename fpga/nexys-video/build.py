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
    args = parser.parse_args()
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
    dirs = [(out / name).relative_to(ROOT).as_posix() for name in ("reference", "input")]
    run(pinned + ["tools/sbt.py", *(f"{emit} {directory}" for directory in dirs)], "emit")
    reference, candidate = (ROOT / directory for directory in dirs)
    verify(reference, candidate)
    tool = shutil.which("vivado.bat" if os.name == "nt" else "vivado")
    if not tool:
        raise FileNotFoundError("Vivado not found in PATH")
    run([tool, "-mode", "batch", "-source", BOARD / "build.tcl",
         "-tclargs", reference, candidate], "implementation", out)


if __name__ == "__main__":
    main()
