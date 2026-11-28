"""Observe the shipped OpenROAD GPL-0323 decision through pinned GDB."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess


BUILD = Path(__file__).resolve().parents[2] / "build/plan06"
NIX = Path("/nix/store")
OPENROAD = NIX / "bccb19a0l8q7g83kdgbabr8fh6j2gf74-openroad-2026-02-17/bin"
GDB = NIX / "r41icz95c9q44fznzaq079b7n179va13-gdb-17.1/bin/gdb"
ELF_HASH = "455d13846ab841554d6dbb130f4d62cdbb15d5ef02a4e71013d7ef2a3cf9e33c"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--types", type=Path, default=BUILD / "probe-types-cache01/types.o")
    parser.add_argument("--check-convergence", action="store_true",
                        help="Also observe named completion in a reduced validation fixture")
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(BUILD)
    typed = args.types.resolve()
    typed.relative_to(BUILD)
    if args.args[:1] != ["--"] or len(args.args) < 2:
        parser.error("supply the original OpenROAD arguments after --")
    if digest(OPENROAD / ".openroad-wrapped") != ELF_HASH:
        raise ValueError("Different OpenROAD ELF")
    lock = json.loads(Path(__file__).with_name("plan06_gpl_trace_types.lock.json").read_bytes())
    if digest(typed) != lock["types_sha256"]:
        raise ValueError("Different source-derived GDB types")
    script = Path(__file__).with_name("plan06_gpl_trace_gdb.py")
    with out.open("x") as handle:
        handle.write(json.dumps(dict(event="observer", openroad_sha256=ELF_HASH,
                                     types_sha256=digest(typed), script_sha256=digest(script),
                                     gdb=str(GDB), argv=args.args[1:])) + "\n")
    env = dict(os.environ, PLAN06_TRACE_FILE=str(out), PLAN06_TYPES_FILE=str(typed),
               PLAN06_EXPECT_ELF=str(OPENROAD / ".openroad-wrapped"),
               PLAN06_TRACE_COMPLETION="1" if args.check_convergence else "0")
    result = subprocess.run([str(GDB), "--nx", "--batch-silent", "-x", str(script),
                             "--args", str(OPENROAD / "openroad"), *args.args[1:]], env=env)
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    if rows[-1].get("event") != "exit" or rows[-1]["code"] != result.returncode:
        raise RuntimeError(f"Unconfirmed OpenROAD exit; see {out}")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
