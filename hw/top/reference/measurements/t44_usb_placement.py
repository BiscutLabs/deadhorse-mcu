"""Apply or verify the USB placement fence on a T44 physical state.

The box comes from the existing USB island on the qualified parent placement.
Group membership comes from the chip map and the verified release partition.
Run with the pinned physical OpenROAD Python executable.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import odb


ROOT = Path(__file__).resolve().parents[4]
PREFIX = "i_chip_core.soc."
USB = PREFIX + "digital.subsystem.usb."
GROUP = "t44_usb"
REFERENCE_ODB = "d9ec8ac75adde07a016b284b67c4698ab77753f9aeb991e589361673f7b73584"
REFERENCE_GEOMETRY = "56ed14a4bb93ed8fdd8308a13a02ea3b423a278db5ab12d9c938417295974a71"
REFERENCE_SDC = "ae001c69fbe611872832e409bd821d40b14f2b963fef8653a629be7f0f38557f"
# Legal-site survey of the first regional placement, in 2000 DBU/µm.
# At the configured 35% density the USB group needs 0.565 mm² of sites.
# This macro-free, site-aligned rectangle provides 0.621 mm².
COMPACT_USB_BOUNDS = (3516800, 6656160, 5117280, 8255520)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text())


def rectangle(box):
    return [box.xMin(), box.yMin(), box.xMax(), box.yMax()]


def envelope(geometry):
    source = read(geometry / "result.json")
    table = geometry / "instances.tsv"
    if (source["odb"] != REFERENCE_ODB or source["tsv_sha256"] != REFERENCE_GEOMETRY
            or digest(table) != REFERENCE_GEOMETRY):
        raise ValueError("USB geometry does not match the measured parent")
    with table.open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    if len({r["name"] for r in rows}) != len(rows) or len(rows) != source["count"]:
        raise ValueError("Missing or duplicate cell in geometry")
    bounds = [f(int(row[key]) for row in rows) for f, key in
              ((min, "xmin"), (min, "ymin"), (max, "xmax"), (max, "ymax"))]
    if bounds != source["bounds_dbu"]:
        raise ValueError("USB fence does not enclose the measured island")
    return bounds, source["dbu_per_um"]


def inventory(chip, mapped):
    chip_receipt = read(chip / "result.json")
    if digest(chip / "physical.json") != chip_receipt["artifact_sha256"]["physical.json"]:
        raise ValueError("Unauthenticated chip netlist")
    receipt = read(mapped / "result.json")
    plan_file = mapped / "usb-region-members.json"
    if digest(plan_file) != receipt["usb_region_members_sha256"]:
        raise ValueError("Unauthenticated release partition")
    plan = read(plan_file)
    if plan["parent_region_odb_sha256"] != REFERENCE_ODB:
        raise ValueError("Release partition uses different geometry")
    if chip_receipt["input_sha256"].get((mapped / "result.json").relative_to(ROOT).as_posix()) != digest(mapped / "result.json"):
        raise ValueError("Release partition belongs to another chip")
    design = read(chip / "physical.json")["modules"]["chip_top"]
    cells = design["cells"]
    names = {name for name in cells if name.startswith(USB)}
    names.update(PREFIX + new for original, new in receipt["replica_renames"].items()
                 if (PREFIX + original).startswith(USB))
    names.update(PREFIX + name for name in plan["new_cells"])
    states = set()
    seen = set()
    for group in plan["groups"]:
        pins = {tuple(row) for row in group["sinks"]}
        if not 0 < len(pins) <= 32 or len(pins) != len(group["sinks"]) or seen & pins:
            raise ValueError("Incomplete or overlapping regional reset loads")
        seen.update(pins)
        states.add(PREFIX + group["release"])
        for owner, pin in pins:
            name = PREFIX + owner
            if pin not in ("RN", "SETN", "SN") or pin not in cells[name]["connections"]:
                raise ValueError(f"Invalid regional reset pin {name}/{pin}")
            states.add(name)
    if not states or not states <= names or not names <= cells.keys():
        raise ValueError("Missing USB register or placement group cell")
    return names, states, design


def attach(block, bounds, members):
    if block.findRegion(GROUP) or block.findGroup(GROUP):
        raise ValueError("USB placement region already exists")
    instances = [block.findInst(name) for name in sorted(members)]
    if any(not cell or cell.getGroup() for cell in instances):
        raise ValueError("Missing or previously assigned USB instance")
    region = odb.dbRegion_create(block, GROUP)
    region.setRegionType("EXCLUSIVE")
    odb.dbBox_create(region, *bounds)
    group = odb.dbGroup_create(block, GROUP)
    region.addGroup(group)
    for cell in instances:
        group.addInst(cell)


def audit(block, bounds, members, states, types, placed):
    region = block.findRegion(GROUP)
    group = block.findGroup(GROUP)
    if (not region or not group or not group.getRegion() or group.getRegion().getName() != GROUP
            or str(region.getRegionType()) != "EXCLUSIVE"
            or {item.getName() for item in region.getGroups()} != {GROUP}
            or list(region.getRegionInsts())
            or [rectangle(box) for box in region.getBoundaries()] != [bounds]):
        raise ValueError("Missing or incorrect USB fence")
    within = {i.getName(): i for i in group.getInsts()}
    missing = members - within.keys()
    # The chip graph audit requires every original island cell to survive.
    # Repair may change an authenticated drive strength or add a physical cell.
    if missing:
        raise ValueError(f"Missing USB placement members: {sorted(missing)[:10]}")
    added = within.keys() - members
    for name in added:
        inst = within[name]
        if (not placed or name in types or not re.fullmatch(
                r"gf180mcu_fd_sc_mcu7t5v0__(?:buf|inv|clkbuf|clkinv)_[1-9][0-9]*",
                inst.getMaster().getName())):
            raise ValueError(f"Unexpected USB group member: {name}")
        outputs = [t for t in inst.getITerms() if str(t.getIoType()) == "OUTPUT"]
        if len(outputs) != 1 or not outputs[0].getNet():
            raise ValueError(f"Missing physical buffer output: {name}")
        net = outputs[0].getNet()
        sinks = [t.getInst().getName() for t in net.getITerms() if str(t.getIoType()) == "INPUT"]
        if net.getBTerms() or not sinks or not set(sinks) <= within.keys():
            raise ValueError(f"Unbound USB repair-buffer loads: {name}")
    if placed:
        outside = []
        for name, inst in within.items():
            a, b, c, d = rectangle(inst.getBBox())
            if (not inst.isPlaced() or a < bounds[0] or b < bounds[1]
                    or c > bounds[2] or d > bounds[3]):
                outside.append(name)
        if outside:
            raise ValueError(f"USB cells outside placement fence: {sorted(outside)[:10]}")
    return dict(members=len(within), release_and_sink_cells=len(states),
                inserted=sorted(within.keys() - members), removed_buffers=sorted(missing))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("attach", "verify"))
    parser.add_argument("--compact", action="store_true",
                        help="Use the site-aligned USB fence measured on the regional placement")
    for name in ("state", "chip", "map", "geometry", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    state = read(args.state)
    if set(state) != {"nl", "pnl", "json_h", "odb", "def", "sdc", "metrics"}:
        raise ValueError("Unexpected placement state views")
    if digest(Path(state["sdc"])) != REFERENCE_SDC:
        raise ValueError("The applied clock and USB exception envelope changed")
    chip_receipt = read(args.chip / "result.json")
    if digest(Path(state["json_h"])) != chip_receipt["artifact_sha256"]["mapped.json"]:
        raise ValueError("The input state's hierarchy differs from the fresh chip")
    old = Path(state["odb"])
    before = digest(old)
    bounds, units = envelope(args.geometry)
    if args.compact:
        x0, y0, x1, y1 = COMPACT_USB_BOUNDS
        if not (bounds[0] <= x0 < x1 <= bounds[2] and bounds[1] <= y0 < y1 <= bounds[3]):
            raise ValueError("Compact USB fence escapes the authenticated parent envelope")
        bounds = list(COMPACT_USB_BOUNDS)
    names, states, design = inventory(args.chip.resolve(), args.map.resolve())
    types = {name: cell["type"] for name, cell in design["cells"].items()}
    db = odb.dbDatabase.create()
    odb.read_db(db, str(old))
    block = db.getChip().getBlock()
    if units != block.getDbUnitsPerMicron():
        raise ValueError("Geometry database units differ")
    # Check every original signal pin and qualify physical cell substitutions
    # against the pinned library before using this placement for the partition.
    sys.path[:0] = [str(ROOT / "tools/physical"), str(ROOT / "tools/timing")]
    from chip_inspect import inspect, qualify_sizes
    graph = inspect(design, block)
    physical_buffers = [n for n in graph["added_cells"] if re.fullmatch(
        r"gf180mcu_fd_sc_mcu7t5v0__(?:clkbuf|buf|clkinv|inv|dlyb|dlyc)_[1-9][0-9]*", n)]
    libs = qualify_sizes({(v["old"], v["new"]) for v in graph["replacements"].values()},
                         bool(graph["passive_diodes"]), physical_buffers)
    adding = args.mode == "attach"
    if adding:
        attach(block, bounds, names)
    result = audit(block, bounds, names, states, types, placed=not adding)
    out.mkdir(parents=True, exist_ok=False)
    updated = old
    if adding:
        updated = out / "chip_top.odb"
        odb.write_db(db, str(updated))
    # Downstream consumers receive views exported from the checked ODB. This
    # also applies after placement and CTS when verify leaves the ODB intact.
    views = {"def": out / "chip_top.def", "nl": out / "chip_top.v", "pnl": out / "chip_top.pnl.v"}
    script = out / "export.tcl"
    script.write_text(f"read_db {{{updated}}}\nwrite_def {{{views['def']}}}\n"
                      f"write_verilog {{{views['nl']}}}\nwrite_verilog -include_pwr_gnd {{{views['pnl']}}}\n")
    with (out / "export.log").open("w") as log:
        subprocess.run(["openroad", "-exit", str(script)], check=True, stdout=log, stderr=subprocess.STDOUT)
    state.update({key: str(path) for key, path in views.items()}, odb=str(updated), metrics={})
    if digest(old) != before:
        raise ValueError("Input placement changed")
    result.update(mode=args.mode, bounds_dbu=bounds, input_odb_sha256=before,
                  original_cells_checked=graph["original_cells"], library_sha256=libs,
                  view_sha256={name: digest(Path(path)) for name, path in state.items()
                               if isinstance(path, str)},
                  state_sha256=digest(args.state), source_sha256=digest(Path(__file__)))
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    (out / "state_out.json").write_text(json.dumps(state, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
