"""Inventory package-strap combinational fanout to first state on a production map."""
import argparse
from collections import Counter, defaultdict, deque
import hashlib
import json
from itertools import product
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RECEIVERS = {
    "CLK_SRC_SEL": ("analog[1].pad", "analog_PAD", 1, "in_c"),
    "POR_BYPASS": ("inputs[2].pad", "input_PAD", 2, "in_c"),
    "AON_CLK_SEL": ("inputs[1].pad", "input_PAD", 1, "in_c"),
    "BOOT_MODE": ("bidir[2].pad", "bidir_PAD", 2, "bi_24t"),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(module):
    cells = module["cells"]
    outputs = {bit for port in module["ports"].values() if port["direction"] != "input"
               for bit in port["bits"] if isinstance(bit, int)}
    loads = defaultdict(list)
    for name, cell in cells.items():
        for pin, bits in cell["connections"].items():
            if cell["port_directions"][pin] == "input":
                for bit in bits:
                    if isinstance(bit, int):
                        loads[bit].append((name, pin))
    results = {}
    for signal, (receiver, port, index, master) in RECEIVERS.items():
        cell = cells[receiver]
        bit = module["ports"][port]["bits"][index]
        if cell["type"] != "gf180mcu_fd_io__" + master or cell["connections"]["PAD"] != [bit]:
            raise ValueError(f"Wrong receiver master or package connection for {signal}")
        lane, = cell["connections"]["Y"]
        todo = deque([lane])
        seen = set()
        endpoints = {}
        combinational = {}
        while todo:
            net = todo.popleft()
            if net in seen:
                continue
            seen.add(net)
            for name, pin in loads[net]:
                found = cells[name]
                kind = found["type"]
                short = kind.removeprefix("gf180mcu_fd_sc_mcu7t5v0__")
                if short == kind or short.startswith(("dff", "sdff", "lat", "icg")):
                    endpoints[name + "/" + pin] = dict(master=kind, pin=pin, input_bit=net,
                                                       source=found["attributes"].get("src"))
                else:
                    bindings = combinational.setdefault(name, dict(master=kind, inputs={}, outputs={}))
                    bindings["inputs"][pin] = net
                    for output, bits in found["connections"].items():
                        if found["port_directions"][output] == "output":
                            bindings["outputs"][output] = bits
                            todo.extend(bits)
        if not endpoints:
            raise ValueError(f"No register or macro endpoints on {signal}")
        if seen & outputs:
            raise ValueError(f"Unreviewed package output in combinational fanout of {signal}")
        results[signal] = dict(pad=f"{port}[{index}]", receiver=receiver, receiver_output_bit=lane,
                               combinational=combinational, ends=endpoints,
                               direct_loads=sorted("/".join(x) for x in loads[lane]),
                               pin_counts=dict(Counter(e["pin"] for e in endpoints.values())))
        if signal == "BOOT_MODE":
            stages = {}
            for endpoint, row in endpoints.items():
                if source_module(row) != "CdcSync":
                    continue
                first = cells[endpoint.rsplit("/", 1)[0]]
                net, = first["connections"]["Q"]
                destinations = loads[net]
                if net in outputs or len(destinations) != 1 or destinations[0][1] != "D":
                    raise ValueError(f"BOOT_MODE reaches a bypassed or shared synchronizer at {endpoint}")
                second_name, _ = destinations[0]
                second = cells[second_name]
                if (first["type"] != second["type"] or first["type"] != "gf180mcu_fd_sc_mcu7t5v0__dffrnq_1"
                        or first["attributes"]["src"] != second["attributes"].get("src")
                        or first["connections"]["CLK"] != second["connections"]["CLK"]):
                    raise ValueError(f"BOOT_MODE synchronizer clock, cell or source changed at {endpoint}")
                stages[endpoint] = second_name + "/D"
            if len(stages) != 4 or len(set(stages.values())) != 4:
                raise ValueError("Expected four distinct live first-to-second stage branches")
            results[signal]["sync_second_inputs"] = stages
    return results


def source_module(endpoint):
    origin = endpoint["source"] or ""
    return re.sub(r"(?:_\d+)?\.sv:\d+(?:\.\d+)?$", "", origin.rsplit("/", 1)[-1])


def check_topology(results):
    expected_pins = {
        "CLK_SRC_SEL": {"CLK": 1199},
        "AON_CLK_SEL": {"CLK": 5191, "D": 8},
        "POR_BYPASS": {"RN": 32, "D": 10},
        "BOOT_MODE": {"D": 5, "SETN": 1},
    }
    # Counts are measured on the reviewed T45 map. A remap that changes the
    # inventory needs a fresh structural review before inheriting this SDC.
    groups = {
        "AON_CLK_SEL": {("ResetBootstrap", "D"): 1, ("SocTestAccess", "D"): 7},
        "POR_BYPASS": {("ResetRelease", "RN"): 32, ("PowerReset", "D"): 2,
                       ("ResetCauses", "D"): 1, ("SocTestAccess", "D"): 7},
        "BOOT_MODE": {("BootModeStrap", "D"): 1, ("CdcSync", "D"): 4,
                      ("CdcPulseCapture", "SETN"): 1},
    }
    for signal, pins in expected_pins.items():
        branch = results[signal]
        counts = Counter(end["pin"] for end in branch["ends"].values())
        if counts != pins:
            raise ValueError(f"Unreviewed {signal} sink inventory: {counts}")
        if signal in groups:
            functions = Counter((source_module(end), end["pin"]) for end in branch["ends"].values()
                                if end["pin"] != "CLK")
            if functions != groups[signal]:
                raise ValueError(f"Unreviewed {signal} endpoint roles: {functions}")
    hf = results["CLK_SRC_SEL"]
    direct = hf["direct_loads"]
    if len(direct) != 1:
        raise ValueError("HF selector must drive one mux select")
    inst, pin = direct[0].rsplit("/", 1)
    if pin != "S" or hf["combinational"][inst]["master"] != "gf180mcu_fd_sc_mcu7t5v0__mux2_1":
        raise ValueError("HF strap no longer selects the reviewed clock mux")
    boot = results["BOOT_MODE"]["ends"]
    sampler, = (name for name, end in boot.items() if source_module(end) == "BootModeStrap")
    return sampler


def write_modes(out, results, sampler):
    modes = {}
    for hf, aon, bypass, boot in product(range(2), repeat=4):
        key = "-".join((("primary", "backup")[hf], ("rc", "external")[aon],
                        ("normal-por", "por-bypass")[bypass], ("normal-boot", "recovery-boot")[boot]))
        objects = [("get_ports", results[name]["pad"], value)
                   for name, value in (("CLK_SRC_SEL", hf), ("AON_CLK_SEL", aon), ("POR_BYPASS", bypass))]
        objects.append(("get_pins", sampler, boot))
        lines = ["# Apply after the matching source/AON base SDC on the reviewed production map."]
        for lookup, name, value in objects:
            lines += [f"set strap_branch [{lookup} {{{name}}}]",
                      f'if {{[llength $strap_branch] != 1}} {{error "Ambiguous strap object {name}"}}',
                      f"set_case_analysis {value} $strap_branch"]
        path = out / (key + ".sdc")
        path.write_text("\n".join(lines) + "\nunset strap_branch\n")
        modes[key] = dict(sdc=path.name, sha256=digest(path))
    return modes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", type=Path, required=True, help="Directory containing mapped.json and its receipt")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    path = args.map / "mapped.json"
    receipt = args.map / "result.json"
    evidence = json.loads(receipt.read_bytes())
    h = digest(path)
    if evidence["status"] != "pass" or evidence["artifact_sha256"][path.name] != h:
        raise ValueError("Unauthenticated production map")
    results = audit(json.loads(path.read_bytes())["modules"]["chip_top"])
    sampler = check_topology(results)
    modes = write_modes(out, results, sampler)
    (out / "result.json").write_text(json.dumps(dict(status="pass", results=results,
        modes=modes, boot_sample_pin=sampler, script_sha256=digest(Path(__file__)),
        map_sha256=h, receipt_sha256=digest(receipt)), indent=2) + "\n")
    for signal, details in results.items():
        print(signal, details["pin_counts"])
    print(f"PASS {len(modes)} mode overlays; boot-only case at {sampler}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
