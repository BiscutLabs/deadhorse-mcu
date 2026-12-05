"""Compare complete Vivado functional exports of the production chip instance."""
import argparse
import hashlib
import re
from pathlib import Path


HOLD_DETOUR = re.compile(rb'[ \t]*\(\*[ \t]+\\PinAttr:I[0-5]:HOLD_DETOUR[ \t]+=[ \t]+"[0-9]+"[ \t]+\*\)[ \t]*')


def chip_evidence(path):
    raw, logical = hashlib.sha256(), hashlib.sha256()
    annotations = 0
    with path.open("rb") as src:
        header = []
        for line in src:
            if not line.startswith(b"//"):
                break
            header.append(line)
        if not any(line.rstrip().endswith(b": chip_core") for line in header):
            raise ValueError("expected Vivado write_verilog -cell core functional export")
        if not line.startswith(b"`timescale"):
            raise ValueError("unexpected chip netlist prologue")
        raw.update(line)
        logical.update(line)
        for line in src:
            raw.update(line)
            if HOLD_DETOUR.fullmatch(line.rstrip(b"\r\n")):
                annotations += 1
            else:
                logical.update(line)
    return raw.hexdigest(), logical.hexdigest(), annotations


def chip_digest(path):
    return chip_evidence(path)[1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    original, routed = map(chip_evidence, (args.before, args.after))
    for name, (raw, logical, annotations) in zip(("before", "after"), (original, routed)):
        print(f"{name}: raw={raw} logic={logical} physical_hold_annotations={annotations}")
    if original[1] != routed[1]:
        raise SystemExit("production chip functional netlist changed")
    print("PASS chip_core functional netlist")
