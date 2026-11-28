"""Exhaustive source-selection check on clock sink pins in the emitted SoC."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[4]
# These are the actual production primitive input pins. No wrapper output is
# substituted for a clock at the end of a hierarchy.
ENDPOINTS = {
    "USB engine": ("digital/subsystem/usb/engine", "UsbEngine", "clk"),
    "main divider": ("clocks/divider", "OscDivider", "clk"),
    "divider reset synchronizer": ("clocks/dividerRelease", "CdcSync", "clk"),
    "source stability counter": ("clocks/executor/counter", "OscStability", "clk"),
    "source cohort release": ("resetDomains", "SocResetDomains", "sourceClock"),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def model_digest(model):
    return digest(json.dumps(model, sort_keys=True, separators=(",", ":")).encode())


def endpoint_value(modules, top, path, leaf_type, pin, inputs):
    """Walk the connected bit through instance ports and single-bit muxes."""
    def trace(module, bit, outer, seen):
        if bit in ("0", "1"):
            return int(bit)
        if bit in seen:
            raise ValueError(f"combinational clock cycle at {module} bit {bit}")
        block = modules[module]
        for name, port in block["ports"].items():
            if port["direction"] == "input" and bit in port["bits"]:
                if port["bits"] != [bit]:
                    raise ValueError(f"multi-bit clock port {module}.{name}")
                return outer(name)
        drivers = [c for c in block["cells"].values() for p, direction in c["port_directions"].items()
                   if direction == "output" and bit in c["connections"][p]]
        if len(drivers) != 1:
            raise ValueError(f"expected one mux or clock alias at {module} bit {bit}")
        gate = drivers[0]
        mux = gate["connections"]
        if gate["type"] == "$buf" and mux["Y"] == [bit] and len(mux["A"]) == 1:
            return trace(module, mux["A"][0], outer, seen | {bit})
        if gate["type"] != "$mux" or mux["Y"] != [bit]:
            raise ValueError(f"unexpected clock driver {module} {gate['type']}")
        if any(len(mux[p]) != 1 for p in ("A", "B", "S")):
            raise ValueError(f"multi-bit clock mux in {module}")
        def value(p):
            return trace(module, mux[p][0], outer, seen | {bit})
        return value("B" if value("S") else "A")

    module = top
    lookup = inputs.__getitem__
    for name in path.split("/"):
        instance = modules[module]["cells"][name]
        def lookup(pin, module=module, instance=instance, previous=lookup):
            bit, = instance["connections"][pin]
            return trace(module, bit, previous, set())
        module = instance["type"]
    if module.split("$", 1)[0] != leaf_type:
        raise ValueError(f"{path} expected {leaf_type}, got {module}")
    return lookup(pin)


def check(modules, top):
    cases = []
    for primary, alternate, select in itertools.product(range(2), repeat=3):
        inputs = dict(oscIn=primary, extClockIn=alternate, clockSourceSelect=select)
        expected = alternate if select else primary
        actual = {name: endpoint_value(modules, top, *sink, inputs)
                  for name, sink in ENDPOINTS.items()}
        cases.append(dict(inputs=inputs, expected=expected, actual=actual,
                          failures=[name for name, value in actual.items() if value != expected]))
    return cases


def raw_counter_fault(modules, top):
    # Introduce an independent raw primary wire down the two instance
    # boundaries. Rewire only the actual stability counter CLK.
    bit, = modules[top]["ports"]["oscIn"]["bits"]
    module = top
    for child in ("clocks", "executor"):
        inst = modules[module]["cells"][child]
        module = inst["type"]
        block = modules[module]
        nets = [net["bits"] for net in block["netnames"].values()]
        nets.extend(port["bits"] for port in block["ports"].values())
        nets.extend(bits for cell in block["cells"].values() for bits in cell["connections"].values())
        local = 1 + max(bit for bits in nets for bit in bits if isinstance(bit, int))
        port = "t45_fault_raw_primary"
        if port in block["ports"] or port in inst["connections"]:
            raise ValueError("fault port collision")
        inst["connections"][port] = [bit]
        inst["port_directions"][port] = "input"
        block["ports"][port] = {"direction": "input", "bits": [local]}
        block["netnames"][port] = {"hide_name": 0, "bits": [local], "attributes": {}}
        bit = local
    modules[module]["cells"]["counter"]["connections"]["clk"] = [bit]


def invert_selection(modules, top):
    block = modules[top]
    selected = block["netnames"]["selectedSourceClock"]["bits"]
    def driver(bits):
        cell, = (c for c in block["cells"].values() for p, d in c["port_directions"].items()
                 if d == "output" and c["connections"][p] == bits)
        return cell
    cell = driver(selected)
    while cell["type"] == "$buf":
        cell = driver(cell["connections"]["A"])
    if cell["type"] != "$mux":
        raise ValueError("selected source is not driven by a mux")
    mux = cell["connections"]
    mux["A"], mux["B"] = mux["B"], mux["A"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mapping", type=Path, required=True, help="Directory containing the production mapping receipt")
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    mapping, out = [(ROOT / item).resolve() for item in (a.mapping, a.output)]
    for item in (mapping, out):
        item.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    receipt_path = mapping / "result.json"
    receipt = json.loads(receipt_path.read_bytes())
    netlist = mapping / "hier.json"
    if receipt["status"] != "mapped" or digest(netlist.read_bytes()) != receipt["checkpoint_sha256"][netlist.name]:
        raise ValueError("unverified production mapping checkpoint")
    sources = receipt["emitted_sha256"]
    if not sources:
        raise ValueError("mapping receipt has no emitted sources")
    for name, expected in sources.items():
        source = (ROOT / name).resolve()
        source.relative_to(ROOT)
        if digest(source.read_bytes()) != expected:
            raise ValueError(f"changed emission: {source}")
    top = "DeadhorseSoc"
    outputs = {}
    for name, change, expected in (
        ("production", None, set()),
        ("inverted-selection", invert_selection, set(ENDPOINTS)),
        ("counter-on-primary", raw_counter_fault, {"source stability counter"}),
    ):
        modules = json.loads(netlist.read_bytes())["modules"]
        if change:
            change(modules, top)
        rows = check(modules, top)
        for row in rows:
            i = row["inputs"]
            sensitive = i["oscIn"] != i["extClockIn"]
            if name == "counter-on-primary":
                sensitive &= i["clockSourceSelect"] == 1
            wanted = expected if sensitive else set()
            if set(row["failures"]) != wanted:
                raise ValueError(f"unexpected {name} clock observations {row}")
        outputs[name] = dict(model_sha256=model_digest(modules), rows=rows)
    result = dict(status="pass", top=top, mapping_commit=receipt["commit"], mapping_sha256=digest(receipt_path.read_bytes()),
                  netlist_sha256=digest(netlist.read_bytes()), checker_sha256=digest(Path(__file__).read_bytes()),
                  command=sys.argv, seconds=time.monotonic()-start, endpoints=ENDPOINTS, cases=outputs,
                  scope="Exhaustive digital truth tables of actual clock connections. Board holds the"
                        " strap fixed while powered. Epoch, duty and pad delays are separate checks.")
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("PASS selected clock at all five sink pins in all eight input states; both wiring faults detected")


if __name__ == "__main__":
    main()
