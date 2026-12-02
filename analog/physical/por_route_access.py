"""Expose the existing POR edge conductors to detailed routing in the T43 abstract."""
import argparse
from pathlib import Path
import re

import pya


# GF180MCU GDS drawing layer and datatype 0. Labels use datatype 10.
DRAWING = {"Metal3": 42, "Metal4": 46, "Metal5": 81, "Via2": 38, "Via3": 40, "Via4": 41}
SIGNALS = {"supplyReset_n", "brownout", "powerOn_n", "threshold[0]", "threshold[1]", "test"}
PIN = re.compile(r" PIN (\S+)\n(.*?) END \1\n", re.S)
OBS_LAYER = re.compile(r"  LAYER (Metal\d) ;\n(.*?)(?=  LAYER| END\n)", re.S)
RECT = re.compile(r"RECT ([^;]+?) ;")


def emit(regions, dbu):
    lines = []
    for layer, region in regions.items():
        if region.is_empty():
            continue
        lines.append(f"   LAYER {layer} ;\n")
        for poly in region.decompose_trapezoids_to_region().each():
            if not poly.is_box():
                raise ValueError(f"Nonrectangular geometry on {layer}")
            box = poly.bbox()
            coords = (box.left, box.bottom, box.right, box.top)
            lines.append("   RECT " + " ".join(f"{v * dbu:.5f}" for v in coords) + " ;\n")
    return "".join(lines)


def corrected_lef(original, layout):
    cell = layout.top_cell()
    if cell.name != "PorBrownoutMacro":
        raise ValueError("Expected the T43 POR layout")
    dbu = layout.dbu
    edge = cell.bbox()
    metal = {layer: pya.Region(cell.begin_shapes_rec(layout.layer(gds, 0))).merged()
             for layer, gds in DRAWING.items()}
    pins = {layer: pya.Region() for layer in ("Metal4", "Metal5")}
    windows = pya.Region()
    names = set()

    def pin(match):
        name, body = match.groups()
        if "USE SIGNAL" not in body:
            return match.group()
        label = re.fullmatch(r"(.*?   LAYER )Metal4 ;\s*RECT ([^;]+?) ;\n  END\n", body, re.S)
        if not label or name in names:
            raise ValueError(f"Unexpected T43 port format for {name}")
        names.add(name)
        box = pya.DBox(*map(float, label[2].split())).to_itype(dbu)
        seed = pya.Region(box)
        contact = metal["Metal4"].interacting(seed)
        if contact.size() != 1 or not (seed - contact).is_empty():
            raise ValueError(f"{name} is not on a single drawn Metal4 conductor")

        # Limit the new port to a local part of the original labelled conductor.
        # Metal5 joins this port only through an existing, fully enclosed Via4.
        near = pya.Region(box.enlarged(round(1.7 / dbu))) & pya.Region(edge)
        m4 = contact & near
        cuts = metal["Via4"].inside(m4)
        m5 = metal["Metal5"].interacting(cuts) & near
        for cut in cuts.each():
            shape = pya.Region(cut)
            landing = metal["Metal5"].interacting(shape)
            if landing.size() != 1 or not (shape - (landing & near)).is_empty():
                raise ValueError(f"Ambiguous Via4 landing for {name}")
        port = {"Metal4": m4, "Metal5": m5}
        for layer, shape in port.items():
            if not (pins[layer] & shape).is_empty():
                raise ValueError(f"Overlapping signal ports at {name}")
            pins[layer].insert(shape)

        # Keep the remainder of the original macro keepout. The strip connects
        # the labelled port to its nearest east/west edge at the saved orientation.
        margin = round(2.8 / dbu)
        left, right = ((edge.left, box.right + margin) if box.center().x < edge.center().x
                       else (box.left - margin, edge.right))
        windows.insert(pya.Box(left, box.bottom - margin, right, box.top + margin))
        return f" PIN {name}\n" + body[:body.index("   LAYER")] + emit(port, dbu) + f"  END\n END {name}\n"

    header, old_obs = original.split(" OBS\n")
    header = PIN.sub(pin, header)
    if names != SIGNALS:
        raise ValueError(f"Unexpected POR signal inventory {names}")
    area = windows.merged() & pya.Region(edge)
    for index in layout.layer_indexes():
        info = layout.get_info(index)
        if (info.layer in DRAWING.values() and info.datatype == 0) or (info.layer, info.datatype) == (46, 10):
            continue
        if not (pya.Region(cell.begin_shapes_rec(index)) & area).is_empty():
            raise ValueError(f"Unmodelled GDS shape on {info} in the access strip")

    obs = {}
    for layer, group in OBS_LAYER.findall(old_obs):
        region = pya.Region()
        for coords in RECT.findall(group):
            region.insert(pya.DBox(*map(float, coords.split())).to_itype(dbu))
        if layer in ("Metal3", "Metal4", "Metal5"):
            foreign = (metal[layer] & area) - pins.get(layer, pya.Region())
            region = (region - area) + foreign
        obs[layer] = region.merged()
    if set(obs) != {f"Metal{i}" for i in range(1, 6)}:
        raise ValueError("Unexpected input obstruction layers")
    for via in ("Via2", "Via3", "Via4"):
        obs[via] = metal[via] & area
    return header + " OBS\n" + emit(obs, dbu) + " END\nEND PorBrownoutMacro\nEND LIBRARY\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--views", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    layout = pya.Layout()
    layout.read(str(args.views / "PorBrownoutMacro.gds"))
    text = corrected_lef((args.views / "PorBrownoutMacro.lef").read_text(), layout)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as out:
        out.write(text)


if __name__ == "__main__":
    main()
