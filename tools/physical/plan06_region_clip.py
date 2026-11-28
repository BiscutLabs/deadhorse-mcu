"""Extract and place a small diagnostic window around the saved region-75 checkpoint."""
import argparse
from collections import Counter
from pathlib import Path
import re
import subprocess
import sys
import time

import odb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan06_round2_regions import box, db_at, overlap
from plan06_round2_prepare import ROOT, load, require, save, sha


BUILD = ROOT / "build/plan06"
STATE = BUILD / "round4-input01/runs/place/02-odb-applydeftemplate/state_out.json"
ENV = BUILD / "third-input01/runs/place/01-openroad-globalplacement/_env.tcl"
GROUP = "p06_reset_75"
ORIENT = {"R0": "N", "MX": "FS", "MY": "FN", "R180": "S"}


def intersection(a, b):
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def rect(bounds):
    x, y, xx, yy = bounds
    return f"( {x} {y} ) ( {xx} {yy} )"


def lattice(start, count, pitch, low, high):
    first = max(0, (low - start + pitch - 1) // pitch)
    last = min(count, (high - start + pitch - 1) // pitch)
    return start + first * pitch, max(0, last - first)


def section(name, entries):
    return [f"{name} {len(entries)} ;", *entries, f"END {name}"]


def extract(out, halo, empty_fence_policy):
    review = load(BUILD / "third-review01/result.json")
    path = Path(load(STATE)["odb"])
    require(sha(STATE) == review["state_sha256"] and sha(path) == review["views_sha256"]["odb"],
            "Unexpected production placement input")
    db, block = db_at(path)
    manifest = load(BUILD / "round4-seed01/nonusb.json")[GROUP]
    target = block.findGroup(GROUP)
    members = {i.getName() for i in target.getInsts()}
    require(members == {manifest["leaf"], *manifest["actual_reset_sinks"]} and len(members) == 33,
            "Unexpected reset group")
    bounds, = [box(shape) for shape in target.getRegion().getBoundaries()]
    require(list(bounds) == manifest["bounds"], "Fence differs from production manifest")
    units = block.getDbUnitsPerMicron()
    # Expand by whole row/site pitches to retain the original rail and site phases.
    representative = next(r for r in block.getRows() if overlap(box(r.getBBox()), bounds))
    dx = (halo*units // representative.getSpacing()) * representative.getSpacing()
    height = representative.getSite().getHeight()
    dy = (halo*units // height) * height
    window = bounds[0]-dx, bounds[1]-dy, bounds[2]+dx, bounds[3]+dy
    lines = ["VERSION 5.8 ;", 'DIVIDERCHAR "/" ;', 'BUSBITCHARS "[]" ;', "DESIGN region_clip ;",
             f"UNITS DISTANCE MICRONS {units} ;", f"DIEAREA {rect(window)} ;"]
    for r in block.getRows():
        x, y, X, Y = box(r.getBBox())
        if not overlap((x,y,X,Y), window) or y < window[1] or Y > window[3]:
            continue
        pitch = r.getSpacing()
        start, count = lattice(x, r.getSiteCount(), pitch, window[0], window[2]-pitch+1)
        if count:
            lines.append(f"ROW {r.getName()} {r.getSite().getName()} {start} {y} {ORIENT[r.getOrient()]} "
                         f"DO {count} BY 1 STEP {pitch} 0 ;")
    edge_sites = set()
    for grid in block.getTrackGrids():
        for k, axis in enumerate(("X", "Y")):
            patterns = getattr(grid, "getNumGridPatterns"+axis)()
            for i in range(patterns):
                origin, total, pitch = getattr(grid, "getGridPattern"+axis)(i)
                start, count = lattice(origin, total, pitch, window[k], window[k+2])
                if count:
                    lines.append(f"TRACKS {axis} {start} DO {count} STEP {pitch} LAYER {grid.getTechLayer().getName()} ;")
                    layer = grid.getTechLayer()
                    # Choose a separate perimeter access point for each cut terminal.
                    if k == 0 and layer.getDirection() == "VERTICAL" and layer.getName() in ("Metal2","Metal3","Metal4","Metal5"):
                        for x in range(start+pitch, start+(count-1)*pitch, pitch):
                            edge_sites.update((x,y,layer.getName()) for y in (window[1]+2,window[3]-2))
                    if k == 1 and layer.getDirection() == "HORIZONTAL" and layer.getName() in ("Metal2","Metal3","Metal4","Metal5"):
                        for y in range(start+pitch, start+(count-1)*pitch, pitch):
                            edge_sites.update((x,y,layer.getName()) for x in (window[0]+2,window[2]-2))

    insts, fixed_edges = {}, []
    for inst in block.getInsts():
        b = box(inst.getBBox())
        if not overlap(b, window):
            continue
        if intersection(b, window) == b:
            insts[inst.getName()] = inst
        elif inst.isFixed():
            fixed_edges.append(intersection(b, window))
    require(members <= insts.keys() and 33 < len(insts) <= 2000, "Incomplete or oversized placement clip")
    aliases = {name: f"i{j}" for j, name in enumerate(sorted(insts))}
    components, groups, nets = [], {}, {}
    for name, inst in sorted(insts.items()):
        x,y = inst.getLocation()
        status = "FIXED" if inst.isFixed() else "PLACED"
        components.append(f"- {aliases[name]} {inst.getMaster().getName()} + {status} "
                          f"( {x} {y} ) {ORIENT[inst.getOrient()]} ;")
        group = inst.getGroup()
        if group:
            groups.setdefault(group.getName(), []).append(aliases[name])
        for pin in inst.getITerms():
            net = pin.getNet()
            if net and net.getSigType() not in ("POWER", "GROUND"):
                nets[net.getName()] = net
    lines += section("COMPONENTS",components)
    obstructions = [intersection(box(p.getBBox()),window) for p in block.getBlockages()
                    if overlap(box(p.getBBox()),window)]
    # An exclusive neighbor whose cells all lie outside the crop still reserves its sites.
    empty_fences = {}
    for region in block.getRegions():
        if region.getName() in groups:
            continue
        for boundary in region.getBoundaries():
            b = box(boundary)
            if overlap(b, window):
                require(region.getRegionType() == "EXCLUSIVE", "Unknown neighboring fence")
                empty_fences.setdefault(region.getName(), []).append(intersection(b, window))
    neighbor_masks = [b for shapes in empty_fences.values() for b in shapes]
    blocked = obstructions + fixed_edges
    if empty_fence_policy == "reserve":
        blocked += neighbor_masks
    if blocked:
        lines += section("BLOCKAGES", [f"- PLACEMENT RECT {rect(b)} ;" for b in blocked])
    regions = []
    for name in sorted(groups):
        region = block.findRegion(name)
        b, = [box(shape) for shape in region.getBoundaries()]
        require(overlap(b,window) and region.getRegionType()=="EXCLUSIVE", "Unknown placement group")
        regions.append(f"- {name} {rect(intersection(b,window))} + TYPE FENCE ;")
    lines += section("REGIONS",regions)

    terminals, wires, projected, net_aliases = [], [], Counter(), {}
    for idx,(name,net) in enumerate(sorted(nets.items())):
        net_id=f"n{idx}"
        net_aliases[net_id]=name
        connections, external = [], set()

        def add_terminal(point, direction):
            # Preserve boundary pull in both axes; equal-position pins of like direction coalesce.
            x=max(window[0]+2,min(window[2]-2,point[0]))
            y=max(window[1]+2,min(window[3]-2,point[1]))
            external.add((x,y,direction))
            projected["original_outside_terminals"] += 1

        for pin in net.getITerms():
            original=pin.getInst().getName()
            if original in aliases:
                connections.append(f"( {aliases[original]} {pin.getMTerm().getName()} )")
            else:
                ok,x,y=pin.getAvgXY()
                require(ok, "Missing checkpoint pin coordinate")
                direction={"INPUT":"OUTPUT","OUTPUT":"INPUT","INOUT":"INOUT"}[pin.getIoType()]
                add_terminal((x,y),direction)
        for pin in net.getBTerms():
            bp = pin.getBPins()
            require(bp and bp[0].getBoxes(), "Missing package pin position")
            x,y,X,Y=box(bp[0].getBoxes()[0])
            add_terminal(((x+X)//2,(y+Y)//2),pin.getIoType())
        anchors=set()
        for direction in sorted({d for x,y,d in external}):
            pins=[p for p in sorted(external) if p[2]==direction]
            for axis in (0,1):
                anchors.update((min(pins,key=lambda p:p[axis]),max(pins,key=lambda p:p[axis])))
        for x,y,direction in sorted(anchors):
            sx,sy,layer=min(edge_sites,key=lambda s:(abs(s[0]-x)+abs(s[1]-y),s))
            edge_sites.remove((sx,sy,layer))
            projected["max_access_displacement_dbu"]=max(projected["max_access_displacement_dbu"],abs(sx-x)+abs(sy-y))
            p=f"cut{len(terminals)}"
            terminals.append(f"- {p} + NET {net_id} + DIRECTION {direction} + USE SIGNAL "
                             f"+ LAYER {layer} ( -1 -1 ) ( 1 1 ) + FIXED ( {sx} {sy} ) N ;")
            connections.append(f"( PIN {p} )")
        wires.append(f"- {net_id} {' '.join(connections)} + USE {net.getSigType()} ;")
    lines += section("PINS",terminals) + section("NETS",wires)
    lines += section("GROUPS",[f"- {g} {' '.join(names)} + REGION {g} ;" for g,names in sorted(groups.items())])
    lines.append("END DESIGN")
    result=out/"clip.def"
    result.write_text("\n".join(lines)+"\n")
    save(out/"bindings.json",dict(instances=aliases,nets=net_aliases))
    return dict(parent=sha(path),source=sha(Path(__file__)),clip_sha256=sha(result),window=window,
                target=GROUP,leaf=manifest["leaf"],members=len(members),target_bounds=bounds,
                counts={g:len(names) for g,names in groups.items()},instances=len(insts),
                nets=len(nets),external_unique=len(terminals),empty_fences=empty_fences,
                empty_fence_policy=empty_fence_policy,**projected)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--halo-um",type=int,choices=(24,96),required=True)
    ap.add_argument("--empty-fences", choices=("reserve","omit"),required=True,
                    help="How to model adjoining fence fragments with no retained member")
    ap.add_argument("--output",type=Path,required=True)
    a=ap.parse_args()
    out=a.output.resolve()
    out.relative_to(BUILD)
    out.mkdir(parents=True,exist_ok=False)
    start=time.monotonic()
    info=extract(out,a.halo_um,a.empty_fences)
    save(out/"extraction.json",info)
    tcl=out/"place.tcl"
    gpl=Path((ENV.parent/"COMMANDS").read_text().split()[-1])
    require(gpl.name=="gpl.tcl" and gpl.is_file(), "Missing pinned stage scripts")
    tcl.write_text(f"""source {{{ENV}}}
set ::env(SCRIPTS_DIR) {{{gpl.parents[1]}}}
read_lef $::env(TECH_LEF)
foreach lef $::env(CELL_LEFS) {{read_lef $lef}}
dict for {{pattern libs}} $::env(CELL_LIBS) {{
  if {{[string match $pattern $::env(DEFAULT_CORNER)]}} {{foreach lib $libs {{read_liberty $lib}}}}
}}
read_def {{{out/'clip.def'}}}
set b [ord::get_db_block]
set ::tech [[ord::get_db] getTech]
if {{[llength [$b getInsts]] != {info['instances']} || [llength [[$b findGroup {GROUP}] getInsts]] != 33}} {{
  error "Unexpected reduced database"
}}
source $::env(SCRIPTS_DIR)/openroad/common/set_routing_layers.tcl
set_macro_extension $::env(GRT_MACRO_EXTENSION)
source $::env(SCRIPTS_DIR)/openroad/common/set_layer_adjustments.tcl
set_debug_level GPL updateNextIter 1
global_placement -density 0.35 -routability_driven -max_phi_coef 1.02 -pad_right 0 -pad_left 0 -init_wirelength_coef 0.25
write_db {{{out/'placed.odb'}}}
""")
    command=["openroad","-no_init","-threads","32","-exit",str(tcl)]
    with (out/"placement.log").open("x") as log:
        proc=subprocess.run(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
    raw=(out/"placement.log").read_text()
    save(out/"run.json",dict(command=command,returncode=proc.returncode,has_checkpoint=(out/"placed.odb").is_file(),
        placer_errors=re.findall(r"\[ERROR (GPL-\d+)\]",raw),
        target_signature="GPL-0307" in raw,seconds=time.monotonic()-start))
    sys.exit(proc.returncode)


if __name__=="__main__":
    main()
