"""Rebuild the debugger's type-only object from authenticated OpenROAD headers."""
import argparse
from pathlib import Path
import subprocess

from plan06_gpl_trace import BUILD, digest
import json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True,
                        help="Checkout of the OpenROAD revision named in the adjacent lock")
    args = parser.parse_args()
    lock = json.loads(Path(__file__).with_suffix(".lock.json").read_bytes())
    out = BUILD / "probe-types-cache01"
    if out != Path("/work/build/plan06/probe-types-cache01"):
        raise ValueError("The pinned DWARF build uses the native /work path")
    out.mkdir(parents=True, exist_ok=True)
    for name, expected in lock["headers"].items():
        source = args.source / name
        if digest(source) != expected:
            raise ValueError(f"Different header at {source}")
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(source.read_bytes())
        if digest(target) != expected:
            raise ValueError(f"Existing header differs at {target}")
    cpp = out / "types.cpp"
    unit = ('#include "nesterovBase.h"\n#include "dbGroup.h"\n'
            'gpl::NesterovBase *observation; gpl::PlacerBase *placement; odb::_dbGroup *dbgroup;\n')
    if cpp.exists() and cpp.read_bytes() != unit.encode():
        raise ValueError("Existing debug-type translation unit differs")
    cpp.write_bytes(unit.encode())
    includes = [out / d for d in ("src/gpl/src", "src/odb/src/db", "include", "src/odb/include",
                                  "src/utl/include", "src/gpl/include")]
    includes += [Path("/nix/store") / p / "include" for p in lock["packages"]]
    tmp = out / "types.candidate.o"
    cmd = [lock["compiler"], "-std=c++20", "-g", "-fstandalone-debug"]
    for directory in includes:
        cmd += ["-I", str(directory)]
    subprocess.run([*cmd, "-c", str(cpp), "-o", str(tmp)], cwd="/work", check=True)
    if digest(tmp) != lock["types_sha256"]:
        raise ValueError("Rebuilt debug types differ from the reviewed object")
    output = out / "types.o"
    if output.exists() and digest(output) != lock["types_sha256"]:
        raise ValueError("Existing debug types differ from the reviewed object")
    tmp.replace(output)
    print(f"{digest(output)}  {output}")


if __name__ == "__main__":
    main()
