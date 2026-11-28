"""Check event-gate and ready-state equations on the mapped GPIOs used by T44."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import re
import time

from scan_cells import expression, groups

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "i_chip_core.soc."


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sources", required=True, type=Path)
    p.add_argument("--screen", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    out = (ROOT/args.output).resolve()
    out.relative_to(ROOT/"build")
    out.mkdir(exist_ok=False)
    start = time.monotonic()
    hashes = {}
    def bind(name, expected=None):
        path = (ROOT/name).resolve()
        digest = sha(path)
        if expected is not None and digest != expected:
            raise ValueError(f"Input changed: {path}")
        hashes[str(path)] = digest
        return path

    for path in (__file__, ROOT/"tools/physical/scan_cells.py", ROOT/"tools/timing/usb_boundary.py"):
        bind(path)
    sources = json.loads(bind(args.sources).read_text())
    for source, expected in sources["input_sha256"].items():
        bind(source, expected)
    assert sources["status"] == "diagnostic_source_inventory"
    mapping, = [Path(path) for path in sources["input_sha256"] if path.endswith("canonical.json")]
    module = json.loads(mapping.read_text())["modules"]["DeadhorseSoc"]
    screen = json.loads(bind(args.screen).read_text())
    assert screen["corner"] == "max_ss_125C_3v00"
    replication, = [path for path in screen["input_sha256"] if path.endswith("/replication.json")]
    replicas = json.loads(bind(replication, screen["input_sha256"][replication]).read_text())
    assert replicas["status"] == "pass"
    origin = {copy["name"]:copy["original"] for copy in replicas["copies"]}
    lib, = [path for path in screen["input_sha256"] if path.endswith(".lib") and "gf180mcu_fd_sc_mcu7t5v0/" in path]
    cell_models = dict(groups(bind(lib, screen["input_sha256"][lib]).read_text(),"cell"))
    def one(items):
        item, = items
        return item
    drivers = {}
    for name, cell in module["cells"].items():
        for pin, bits in cell["connections"].items():
            if cell["port_directions"][pin] == "output":
                for bit in bits:
                    assert bit not in drivers
                    drivers[bit] = (name, pin)

    def cone(root):
        leaves = set()
        functions = {}
        def visit(bit):
            if isinstance(bit, str):
                assert bit in ("0", "1")
                return
            if bit not in drivers:
                leaves.add(bit)
                return
            cell_name, pin = drivers[bit]
            cell = module["cells"][cell_name]
            inputs = cell["connections"]
            if "CLK" in inputs or "CLKN" in inputs:
                assert pin == "Q"
                leaves.add(bit)
                return
            body, = [b for n,b in groups(cell_models[cell["type"]],"pin") if n==pin]
            logic = re.search(r'\bfunction\s*:\s*"([^"]+)"\s*;', body)[1]
            predecessors = {name:one(bits) for name,bits in inputs.items()
                            if cell["port_directions"][name]=="input"}
            functions[bit] = logic, predecessors
            for _, pred in predecessors.items():
                visit(pred)
        visit(root)
        def evaluate(values):
            def value(bit):
                if isinstance(bit, str):
                    return bit == "1"
                if bit in leaves:
                    return values[bit]
                logic, pred = functions[bit]
                return expression(logic, {name:value(child) for name,child in pred.items()})
            return value(root)
        return leaves, evaluate

    report = {}
    for item in sources["pairs"]:
        if (item["category"], item["source_domain"]) != ("functional-event", "input"):
            continue
        port, idx = re.fullmatch(r"(pins_(?:aonExtraIn|inactive_gpioIn))\[(\d)\]", item["start"]).groups()
        channel = int(idx) + (3 if port=="pins_aonExtraIn" else 0)
        prefix = "digital.subsystem.aonGpio.c" + (f"_{channel}" if channel else "") + "."
        state = {name:one(module["netnames"][prefix+name]["bits"]) for name in ("enable","falling","ready")}
        state["pad"] = module["ports"][port]["bits"][int(idx)]
        reset, = [r for r in sources["pairs"] if r["end"] == item["end"] and r["category"]=="same-domain"]
        reset_cell, reset_pin = reset["start"].removeprefix(PREFIX).split("/")
        state["reset_n"] = one(module["cells"][reset_cell]["connections"][reset_pin])
        name, pin = item["end"].removeprefix(PREFIX).split("/")
        cell = module["cells"][name]
        assert cell["type"].endswith("__dffsnq_1") and pin=="SETN"
        leaves, calculate = cone(one(cell["connections"][pin]))
        assert leaves == set(state.values())
        for values in itertools.product([False,True], repeat=len(state)):
            assign = dict(zip(state,values))
            active = (assign["pad"] ^ assign["falling"]) and assign["enable"] and assign["ready"]
            assert calculate(dict(zip(state.values(),values))) == (assign["reset_n"] and not active)

        ready_cell, _ = drivers[state["ready"]]
        ready_pins = module["cells"][ready_cell]["connections"]
        raw_leaves, ready_reset = cone(one(ready_pins["RN"]))
        raw, = raw_leaves
        ready_root, root_pin = drivers[raw]
        assert root_pin == "Q" and origin.get(ready_root,ready_root) == origin.get(reset_cell,reset_cell)
        assert not ready_reset({raw:False}) and ready_reset({raw:True})
        ready_d = one(ready_pins["D"])
        rd_leaves, rd = cone(ready_d)
        assert state["enable"] in rd_leaves and state["ready"] in rd_leaves
        for values in itertools.product([False,True], repeat=len(rd_leaves)):
            assign = dict(zip(sorted(rd_leaves), values))
            if assign[state["enable"]] and assign[state["ready"]]:
                assert rd(assign)
            if not assign[state["enable"]]:
                assert not rd(assign)
        # A concrete logical counterexample to unrestricted *internal* width.
        # Time is relative to the enable flop transition (no cell-delay claim).
        trace = []
        for t,pad,en in ((-1,False,True),(0,True,True),(0.1,True,False),(1000,False,False)):
            assign = dict(pad=pad,enable=en,ready=True,falling=False,reset_n=True)
            setn = calculate({bit:assign[key] for key,bit in state.items()})
            trace.append(dict(time_ns=t,pad=pad,enable=en,set_n=setn))
        assert [row["set_n"] for row in trace] == [True,False,True,True]
        report[channel] = dict(end=item["end"], setn_inputs=state, ready_reg=ready_cell,
                               ready_reset_leaf=ready_root, event_reset_leaf=reset_cell,
                               ready_D_rows=2**len(rd_leaves), setn_rows=2**len(leaves),
                               live_disable_zero_delay_trace=trace)
    assert set(report) == set(range(6)) and all(sha(Path(p))==h for p,h in hashes.items())
    result = dict(status="pass mapped equations", input_sha256=hashes, seconds=time.monotonic()-start,
                  scope="All Boolean combinations on mapped digital boundary. The trace is illustrative zero-delay logic; "
                        "silicon can reject or distort a short overlap.", channels=report)
    (out/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print("Verified capture and ready cones on six channels; live disable can truncate an event")


if __name__ == "__main__":
    main()
