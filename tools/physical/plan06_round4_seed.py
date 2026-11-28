"""Fix the seven members of two small Round 2 fences on legal local row sites."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import time

import odb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan06_round2_prepare import ROOT, load, require, save, sha
from plan06_round2_regions import box, center, db_at, overlap

PARENT = ROOT / "build/plan06/round2-run01/groups"
ORIGINAL = {
    "state_out.json": "bbc9d8bde738e9fd9b2b4ce389d6284c09294c1fc39ad776cb16096e80f72859",
    "chip_top.odb": "162fabd4b2d04355a7839f94f30ecc118c50afeca07bbd85ede00d84bdcac6bf",
    "nonusb.json": "8ec79a7f9277369e7f4cb53c1e6e40748f8ed8d8adba85a10d7fa3dc488f665a",
}
NAMES = ("p06_reset_365", "p06_reset_366")


def inside(a, b):
    return b[0] <= a[0] and b[1] <= a[1] and a[2] <= b[2] and a[3] <= b[3]


def cells(row):
    return [row["leaf"], *row["actual_reset_sinks"]]


def rails(inst):
    return {pin.getMTerm().getName(): pin.getNet().getName() if pin.getNet() else None
            for pin in inst.getITerms() if pin.getMTerm().getSigType() in ("POWER", "GROUND")}


def geometry(block, name, row, before_legalization=False):
    members = set(cells(row))
    limits = tuple(row["bounds"])
    require(inside(limits, box(block.getCoreArea())), "Fence outside core " + name)
    obstacles = [box(b.getBBox()) for b in block.getBlockages() if overlap(box(b.getBBox()), limits)]
    for i in block.getInsts():
        # Global placement uses continuous coordinates. Detailed placement
        # subsequently legalizes movable instances around these fixed seeds.
        obstacle = i.isFixed() if before_legalization else i.isPlaced()
        if obstacle and i.getName() not in members and overlap(box(i.getBBox()), limits):
            obstacles.append(box(i.getBBox()))
    for reg in block.getRegions():
        if reg.getName() != name:
            for shape in reg.getBoundaries():
                require(not overlap(box(shape), limits), "Overlap with another fence " + reg.getName())
    rows = [r for r in block.getRows() if overlap(box(r.getBBox()), limits)]
    return limits, obstacles, rows


def row_sites(inst, limits, rows):
    master = inst.getMaster()
    for r in rows:
        pitch = r.getSpacing()
        a, y, b, Y = box(r.getBBox())
        if (r.getDirection() != "HORIZONTAL" or r.getOrient() not in ("R0", "MX")
                or r.getSite().getName() != master.getSite().getName()
                or Y-y != master.getHeight() or b-a != r.getSiteCount()*pitch):
            continue
        for x in range(a, b-master.getWidth()+1, pitch):
            target = (x, y, x+master.getWidth(), Y)
            if inside(target, limits):
                yield target, r.getOrient(), pitch, r.getName()


def lock(block, group, row):
    limits, occupied, rows = geometry(block, group, row)
    center_x = (limits[0]+limits[2])//2
    center_y = (limits[1]+limits[3])//2
    selected = {}
    for name in cells(row):
        inst = block.findInst(name)
        require(inst and inst.getPlacementStatus() == "NONE", "Unexpected original placement " + name)
        options = []
        for target, orient, pitch, row_name in row_sites(inst, limits, rows):
            x, y, X, Y = target
            # Reserve the same four sites of padding used to size the fence.
            padded = (x-2*pitch, y, X+2*pitch, Y)
            if not inside(padded, limits) or any(overlap(padded, o) for o in occupied):
                continue
            rank = abs((x+X)//2-center_x)+abs((y+Y)//2-center_y)
            options.append((rank, target, orient, padded, row_name))
        require(options, "No local legal site for " + name)
        _, target, orient, padded, row_name = min(options)
        inst.setOrient(orient)
        inst.setLocation(*target[:2])
        inst.setPlacementStatus("LOCKED")
        require(box(inst.getBBox()) == target, "Transformed cell differs from chosen site")
        occupied.append(padded)
        selected[name] = dict(bbox=list(target), row=row_name, orient=orient,
                              master=inst.getMaster().getName(), rails=rails(inst))
    return selected


def verify(block, records, selected, before_legalization=False):
    distances = {}
    for group, row in records.items():
        require(not block.findRegion(group) and not block.findGroup(group), "Tiny fence remains " + group)
        limits, occupied, rows = geometry(block, group, row, before_legalization)
        leaf = block.findInst(row["leaf"])
        distances[group] = {}
        for name in cells(row):
            expected = selected[name]
            inst = block.findInst(name)
            require(inst and inst.getMaster().getName() == expected["master"]
                    and not inst.getGroup() and inst.getPlacementStatus() == "LOCKED"
                    and rails(inst) == expected["rails"], "Wrong fixed cell/rails " + name)
            target = tuple(expected["bbox"])
            require(box(inst.getBBox()) == target and inst.getOrient() == expected["orient"],
                    "Fixed placement changed " + name)
            require(any(t == target and o == expected["orient"] and r == expected["row"]
                        for t, o, _, r in row_sites(inst, limits, rows)), "Lost legal row " + name)
            require(not any(overlap(target, o) for o in occupied), "Overlapping seed " + name)
            occupied.append(target)
            x, y = center(inst)
            lx, ly = center(leaf)
            dist = abs(x-lx)+abs(y-ly)
            require(dist <= row["max_distance_dbu"], "Leaf-to-sink limit " + name)
            if name != row["leaf"]:
                distances[group][name] = dist
    return distances


def unchanged_def(path, moved):
    # Canonical output of the same pinned writer. Hash every line except the
    # seven placement records, the two removed regions/groups and their counts.
    h = hashlib.sha256()
    omitted = Counter()
    section = None
    skipping = False
    with path.open("rb") as stream:
        for line in stream:
            tok = line.split()
            if tok and tok[0] in (b"COMPONENTS", b"REGIONS", b"GROUPS"):
                section = tok[0]
                if section != b"COMPONENTS":
                    h.update(section + b"\n")
                    continue
            if tok[:1] == [b"END"]:
                section = None
            if not skipping and tok[:1] == [b"-"] and section:
                n = tok[1].decode()
                if ((section == b"COMPONENTS" and n in moved)
                        or (section in (b"REGIONS", b"GROUPS") and n in NAMES)):
                    skipping = True
                    omitted[(section.decode(), n)] += 1
            if skipping:
                if tok and tok[-1] == b";":
                    skipping = False
            else:
                h.update(line)
    require(not skipping, "Malformed DEF record")
    return h.hexdigest(), omitted


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("prepare", "verify"))
    ap.add_argument("--state", type=Path, required=True)
    ap.add_argument("--seed", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--before-legalization", action="store_true",
                    help="After global placement check fixed obstacles; after detailed placement check all neighbors")
    a = ap.parse_args()
    if a.before_legalization and a.mode != "verify":
        ap.error("--before-legalization can only be used with verify")
    start = time.time()
    statefile, output = a.state.resolve(), a.output.resolve()
    for p in (statefile, output):
        p.relative_to(ROOT/"build")
    output.mkdir(parents=True, exist_ok=False)
    state = load(statefile)
    source = Path(state["odb"])
    require(all(sha(PARENT/n) == h for n, h in ORIGINAL.items()), "Unmatched Round 2 parent")
    db, block = db_at(source)
    manifest = load(PARENT/"nonusb.json")
    groups = {name: manifest.pop(name) for name in NAMES}
    moved = {n for row in groups.values() for n in cells(row)}
    require(len(moved) == 7 and len(manifest) == 365, "Unexpected seed membership")
    if a.mode == "verify":
        require(a.seed, "Supply the prior seed receipt")
        seed = load(a.seed)
        require(seed["parent"] == ORIGINAL and seed["groups"] == groups
                and sha(a.seed.parent/"chip_top.odb") == seed["odb_sha256"], "Unmatched seed")
        distances = verify(block, groups, seed["placements"], a.before_legalization)
        save(output/"result.json", dict(status="verified", seed_sha256=sha(a.seed),
             source_odb_sha256=sha(source), distances_dbu=distances, seconds=time.time()-start,
             overlap_scope="fixed_obstacles" if a.before_legalization else "all_placed_neighbors"))
        return
    require(statefile == PARENT/"state_out.json" and source == PARENT/"chip_top.odb",
            "Prepare only from intact post-PDN grouped parent")
    keep = set(manifest) | {"t44_usb"}
    names = lambda objects: {o.getName() for o in objects}
    require(names(block.getGroups()) == names(block.getRegions()) == keep|set(NAMES),
            "Unexpected original groups/regions")
    selected = {}
    for name, row in groups.items():
        g, reg = block.findGroup(name), block.findRegion(name)
        require(names(g.getInsts()) == set(cells(row)) and g.getRegion().getName() == name
                and [list(box(b)) for b in reg.getBoundaries()] == [row["bounds"]], "Changed fence " + name)
        selected.update(lock(block, name, row))
        odb.dbGroup.destroy(g)
        odb.dbRegion.destroy(reg)
    require(names(block.getGroups()) == names(block.getRegions()) == keep, "Unexpected removed groups")
    distances = verify(block, groups, selected)
    dest, deffile = output/"chip_top.odb", output/"chip_top.def"
    odb.write_db(db, str(dest))
    odb.write_def(block, str(deffile))
    original_def, original_omissions = unchanged_def(PARENT/"chip_top.def", moved)
    actual, omissions = unchanged_def(deffile, moved)
    require(actual == original_def, "DEF changed outside approved seven placement records and two fences")
    required = Counter({("COMPONENTS", n): 1 for n in moved})
    before = required + Counter({(s, n): 1 for s in ("GROUPS", "REGIONS") for n in NAMES})
    require(omissions == required and original_omissions == before, "Unexpected changes in DEF records")
    save(output/"nonusb.json", manifest)
    state.update(odb=str(dest), **{"def": str(deffile)})
    save(output/"state_out.json", state)
    save(output/"seed.json", dict(status="prepared", parent=ORIGINAL, groups=groups, placements=selected,
         distances_dbu=distances, dbu_per_micron=block.getDbUnitsPerMicron(), unchanged_def_sha256=actual,
         odb_sha256=sha(dest), def_sha256=sha(deffile), state_sha256=sha(output/"state_out.json"),
         manifest_sha256=sha(output/"nonusb.json"), source_sha256=sha(Path(__file__)),
         start_unix=start, end_unix=time.time()))
    print("Verified seven fixed cells; preserved 365 non-USB fences and the USB fence")


if __name__ == "__main__":
    main()
