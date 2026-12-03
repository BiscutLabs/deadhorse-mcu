"""Verify all emitted bytes and the exact board HDL module inventory."""
import argparse
import hashlib
from pathlib import Path
import re

BOARD = Path(__file__).resolve().parent
FPGA = BOARD.parent
MODULES = {
    "nexys-video/top.sv": {"nexys_video_top"},
    "nexys-video/cells/FpgaClockGateCell.sv": {"FpgaClockGateCell"},
    "nexys-video/cells/simulation.sv": {"BUFG", "BUFGCE", "MMCME2_BASE", "IOBUF"},
}


def manifest(directory):
    files = sorted(path for path in directory.rglob("*") if path.is_file())
    if not files or not (directory / "filelist.f").is_file():
        raise ValueError(f"Missing emitter output in {directory}")
    return {path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in files}


def verify(reference, candidate, board_tree=FPGA):
    if reference.resolve() == candidate.resolve():
        raise ValueError("Use two independently generated emissions")
    before, after = manifest(reference), manifest(candidate)
    differences = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    if differences:
        raise ValueError(f"Emission mismatch: {differences}")
    actual = {}
    for source in board_tree.rglob("*"):
        if source.suffix.lower() not in {".v", ".sv", ".vh", ".svh", ".vhd", ".vhdl"}:
            continue
        name = source.relative_to(board_tree).as_posix()
        body = re.sub(r"/\*.*?\*/|//[^\n]*", " ", source.read_text(), flags=re.S)
        if re.search(r"`(?:include|define)\b", body):
            raise ValueError(f"Board HDL cannot import or define extra source: {name}")
        modules = re.findall(r"\bmodule\s+([^\s(#;]+)", body)
        if len(modules) != len(set(modules)):
            raise ValueError(f"Duplicate module in {name}")
        actual[name] = set(modules)
    if actual != MODULES:
        raise ValueError(f"Board module inventory differs: {actual}")
    print(f"Verified {len(before)} emitter files and {sum(map(len, actual.values()))} board modules")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    if args.reference.resolve() == args.candidate.resolve():
        parser.error("Use two independently generated emissions")
    verify(args.reference, args.candidate)
