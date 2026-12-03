"""Prove the routed board reference-clock and startup phase by checking each transition."""
import argparse
from functools import cache
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Graph:
    def __init__(self, evidence):
        self.logic, self.wires, self.registers = {}, {}, {}
        self.raw_period = None
        for line in evidence.read_text().splitlines():
            kind, name, *args = line.split("\t")
            if kind in {"LEAF", "LOGIC"}:
                self.logic[name] = args
            elif kind == "WIRE":
                self.wires[name] = args[0]
            elif kind == "FF":
                primitive, initial = args
                require(initial == "1'b0", f"Nonzero or unspecified initial state {name}")
                self.registers[name] = primitive
            elif kind == "CLOCK" and name == "mmcm48":
                self.raw_period = float(args[0])
            else:
                raise ValueError(f"Unknown routed record {line}")
        require(len(self.registers) == 41, "Missing board phase registers")
        require(self.raw_period and abs(self.raw_period - 1000 / 48) < .001,
                "Wrong routed raw reference clock")

    def model(self, current, mask):
        @cache
        def value(pin):
            if pin in current:
                return current[pin]
            primitive, *args = self.logic[pin]
            if primitive in {"GND", "VCC"}:
                return mask if primitive == "VCC" else 0
            require(primitive.startswith("LUT") or primitive == "CARRY4",
                    f"Unexpected input to board phase logic: {pin}")
            parameter, *inputs = args
            values = [value(n) for n in inputs]
            if primitive == "CARRY4":
                output, bit_text = re.fullmatch(r"(CO|O)\[(\d)\]", parameter).groups()
                bit = int(bit_text)
                carry = values[0] | values[1]
                for lane in range(bit + 1):
                    data, select = values[2 + lane], values[6 + lane]
                    if lane == bit and output == "O":
                        return carry ^ select
                    carry = (select & carry) | ((mask ^ select) & data)
                return carry
            table = int(parameter.split("'h")[1], 16)
            # Shannon expansion indexes LUT INIT with I0 as the low address bit.
            def lut(bits, truth):
                if not bits:
                    return mask if truth & 1 else 0
                select = bits[-1]
                count = 1 << (len(bits) - 1)
                left = lut(bits[:-1], truth)
                right = lut(bits[:-1], truth >> count)
                return left ^ (select & (left ^ right))
            return lut(values, table)

        def leg(name, port):
            return value(self.wires[name + "/" + port])

        def next_value(name):
            enable = leg(name, "CE")
            reset = leg(name, "CLR" if self.registers[name] == "FDCE" else "R")
            return (mask ^ reset) & ((enable & leg(name, "D")) | ((mask ^ enable) & current[name + "/Q"]))

        return next_value, leg


def bit_column(bit, width):
    size = (1 << width) // 8
    if bit < 3:
        data = bytes([[0xaa, 0xcc, 0xf0][bit]]) * size
    else:
        run = 1 << (bit - 3)
        data = (bytes(run) + bytes([255]) * run) * (size // (2 * run))
    return int.from_bytes(data, "little")


def counter(graph, prefix, width, output, terminal, startup):
    count = 1 << width
    mask = (1 << count) - 1
    names = [f"{prefix}_reg[{i}]" for i in range(width)]
    columns = {name + "/Q": bit_column(i, width) for i, name in enumerate(names)}
    ready_q = "clock_ready_reg/Q"
    end = 1 << terminal
    for ready, level in product((0, 1), repeat=2):
        valid = ((1 << (terminal + 1)) - 1) if not startup or not level else (1 << (terminal + 1))
        current = {**columns, ready_q: mask * ready, output + "/Q": mask * level}
        next_value, leg = graph.model(current, mask)

        def exact(name, actual, expected):
            mismatch = (actual ^ expected) & valid
            if mismatch:
                witness = (mismatch & -mismatch).bit_length() - 1
                raise ValueError(f"{prefix} transition mismatch at count={witness}, ready={ready}, "
                                 f"output={level}, destination={name}")

        for name in [*names, output]:
            if startup:
                require(graph.registers[name] == "FDCE", f"Missing asynchronous board reset at {name}")
                exact(name, leg(name, "CLR"), mask * (not ready))
            else:
                require(graph.registers[name] == "FDRE", f"Unexpected asynchronous divider reset at {name}")
        for name in names:
            old = columns[name + "/Q"]
            # At bit position n the shifted column encodes the bit of n+1.
            increment = old >> 1
            if startup:
                expected = old if level else increment
            else:
                expected = increment & (mask ^ end)
            exact(name, next_value(name), expected if ready else 0)
        expected = (current[output + "/Q"] | end) if startup else (current[output + "/Q"] ^ end)
        exact(output, next_value(output), expected if ready else 0)


def lock(graph):
    names = ["lock_meta_reg", "clock_ready_reg"]
    for locked, meta, ready in product((0, 1), repeat=3):
        current = {"mmcm/LOCKED": locked, names[0] + "/Q": meta, names[1] + "/Q": ready}
        nxt, leg = graph.model(current, 1)
        for name in names:
            require(graph.registers[name] == "FDCE" and leg(name, "CLR") == 1 - locked,
                    f"Unexpected asynchronous lock-loss behavior at {name}")
        require(nxt(names[0]) == locked and nxt(names[1]) == locked * meta,
                "Clock-ready does not follow the two qualified raw edges after lock")


def verify(graph):
    lock(graph)
    groups = [("por_count", 5, "por_level_reg", 23, False),
              ("lf_count", 10, "lf_level_reg", 731, False),
              ("startup", 21, "board_up_reg", 1439999, True)]
    notes = []
    for prefix, width, output, term, startup in groups:
        counter(graph, prefix, width, output, term, startup)
        # An independent reference with an early edge must disagree on a reachable count.
        try:
            counter(graph, prefix, width, output, term - 1, startup)
        except ValueError as error:
            require(str(error).startswith(f"{prefix} transition mismatch at count={term-1}, ready=1, output=0"),
                    f"Wrong negative-control witness: {error}")
            notes.append(str(error))
        else:
            raise ValueError(f"Undetected one-edge shift in {prefix}")
    return notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("report_directory", type=Path)
    args = parser.parse_args()
    dcp = args.checkpoint.resolve(strict=True)
    out = args.report_directory.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    inputs = [dcp, HERE / "extract.tcl", Path(__file__).resolve()]
    hashes = {str(p): digest(p) for p in inputs}
    executable = shutil.which("vivado.bat" if os.name == "nt" else "vivado")
    require(executable, "Vivado unavailable")
    with (out / "vivado.log.txt").open("w") as log:
        subprocess.run([executable, "-mode", "batch", "-source", str(HERE / "extract.tcl"),
                        "-tclargs", str(dcp)], cwd=out, stdout=log, stderr=subprocess.STDOUT, check=True)
    notes = verify(Graph(out / "board.tsv"))
    require({str(p): digest(p) for p in inputs} == hashes, "Proof or checkpoint changed while running")
    (out / "result.json").write_text(json.dumps({"inputs_sha256": hashes, "negative_controls": notes,
        "por_first_rise": 24, "lf_first_rise": 732, "board_up_rise": 1440000}, indent=2) + "\n")
    print("PASS routed board phase: POR/LF toggle every 24/732 enabled raw edges; "
          "board-up rises on raw edge 1440000; all three off-by-one controls rejected")


if __name__ == "__main__":
    main()
