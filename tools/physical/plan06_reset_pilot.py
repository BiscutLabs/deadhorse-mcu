"""Prepare the approved D127 checkpoint or verify its retired reset groups."""
import argparse
from collections import Counter
import hashlib
from pathlib import Path
import re
import sys

import odb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan06_reset_sites import MAP_SHA, ODB_SHA, SEED
from plan06_round2_prepare import ROOT, load, require, save, sha
from plan06_round2_regions import box, center, db_at
from plan06_round4_seed import cells, inside, rails


BUILD = ROOT / "build/plan06"
PILOT = BUILD / "reset-site-pilot-risk02-minmax/result.json"
SITES = BUILD / "reset-site-feasibility02/sites.json"
OUT = BUILD / "d127-seed01"


def check_def(path, selected):
    """Hash the archived DEF with only the approved section and position edits."""
    sites = {member.encode(): site for group in selected.values() for member,site in group.items()}
    retired = {name.encode() for name in selected}
    digest = hashlib.sha256()
    seen = Counter()
    section = None
    dropping = False
    with (SEED/"chip_top.def").open("rb") as stream:
        for line in stream:
            words = line.split(maxsplit=3)
            if words[:1] in ([b"REGIONS"], [b"GROUPS"]):
                section = words[0]
                require(words[1:] == [b"365", b";"], "Wrong original fence count")
                line = line.replace(b"365", b"325", 1)
                seen[section] += 1
            elif words[:1] == [b"COMPONENTS"]:
                section = b"COMPONENTS"
            elif words[:1] == [b"END"]:
                require(not dropping, "Unterminated fence record")
                section = None
            elif words[:1] == [b"-"] and section in (b"REGIONS", b"GROUPS") and words[1] in retired:
                dropping = True
                seen[(section, words[1])] += 1
            elif words[:1] == [b"-"] and section == b"COMPONENTS" and words[1] in sites:
                x,y,orient = sites[words[1]]
                def_orient = {"R0":"N", "MX":"FS"}[orient]
                line, count = re.subn(rb"\+ PLACED \( [0-9]+ [0-9]+ \) (?:N|FS) ;",
                                      f"+ FIXED ( {x} {y} ) {def_orient} ;".encode(), line)
                require(count == 1, "Unexpected original component record")
                seen[words[1]] += 1
            if dropping:
                dropping = not line.rstrip().endswith(b";")
            else:
                digest.update(line)
    expected = Counter([*sites, b"REGIONS", b"GROUPS", *((s,n) for s in (b"REGIONS",b"GROUPS") for n in retired)])
    require(not dropping and seen == expected and digest.hexdigest() == sha(path),
            "DEF differs outside the approved pilot changes")


def inputs():
    require(sha(PILOT) == "0e219ea6935d16d4339bf8b4b9780087f920ea1c276a53fa99dce805c64df5f1" and
            sha(SITES) == "cabbcb8f4f2f750053e3a2c1ba2b9f316341e61bb97953a152a9bd40b3421258" and
            sha(SEED/"nonusb.json") == MAP_SHA, "D127 approval inputs changed")
    sites = load(SITES)
    selected = {name: sites[name] for name in load(PILOT)["groups"]}
    groups = load(SEED/"nonusb.json")
    require(len(selected) == 40 and sum(map(len, selected.values())) == 1318 and
            all(set(placements) == set(cells(groups[name])) for name, placements in selected.items()),
            "Approved pilot membership changed")
    return selected, groups


def check(block, selected, groups):
    active = (groups.keys() - selected.keys()) | {"t44_usb"}
    require({g.getName() for g in block.getGroups()} == active and
            {r.getName() for r in block.getRegions()} == active, "Unexpected remaining fence inventory")
    distances = []
    for name, placements in selected.items():
        original = groups[name]
        leaf_x, leaf_y = center(block.findInst(original["leaf"]))
        for member, (x, y, orient) in placements.items():
            inst = block.findInst(member)
            bounds = box(inst.getBBox())
            require(inst.getPlacementStatus() == "LOCKED" and not inst.getGroup() and
                    inst.getOrient() == orient and bounds[:2] == (x,y) and inside(bounds,original["bounds"]) and
                    rails(inst) == {"VDD":"VDD","VNW":"VDD","VPW":"VSS","VSS":"VSS"}, "Bad lock: " + member)
            if member != original["leaf"]:
                cx, cy = center(inst)
                distance = abs(cx-leaf_x) + abs(cy-leaf_y)
                require(distance <= original["max_distance_dbu"], "Reset span exceeded: " + member)
                distances.append(distance)
    return dict(locks=sum(map(len, selected.values())), distances=len(distances), max_distance_dbu=max(distances))


def prepare(selected, groups):
    require(sha(SEED/"state_out.json") == "63759592c8b474b7ba4ee5a582751ba12b063410f99d2b619f20cc9ebdec6d20" and
            sha(SEED/"chip_top.odb") == ODB_SHA, "D122 checkpoint changed")
    parent = load(SEED/"state_out.json")
    db, block = db_at(Path(parent["odb"]))
    OUT.mkdir(exist_ok=False)
    for name, placements in selected.items():
        group = block.findGroup(name)
        region = group.getRegion()
        require(region.getName() == name and region.getRegionType() == "EXCLUSIVE" and
                [list(box(r)) for r in region.getBoundaries()] == [groups[name]["bounds"]] and
                {i.getName() for i in group.getInsts()} == set(placements), "Unexpected fence: " + name)
        for member, (x,y,orient) in placements.items():
            inst = block.findInst(member)
            require(inst.getPlacementStatus() == "PLACED", "Unexpected existing lock: " + member)
            inst.setOrient(orient)
            inst.setLocation(x,y)
            inst.setPlacementStatus("LOCKED")
        odb.dbGroup.destroy(group)
        odb.dbRegion.destroy(region)
    odbfile, deffile = OUT/"chip_top.odb", OUT/"chip_top.def"
    odb.write_db(db, str(odbfile))
    odb.write_def(block, str(deffile))
    check_def(deffile, selected)
    read_db, read_block = db_at(odbfile)
    result = check(read_block, selected, groups)
    save(OUT/"nonusb.json", {k:v for k,v in groups.items() if k not in selected})
    save(OUT/"state_out.json", dict(parent, odb=str(odbfile), **{"def":str(deffile)}))
    save(OUT/"result.json", dict(result, source_odb=ODB_SHA, approved_pilot=sha(PILOT),
                                 odb_sha256=sha(odbfile), def_sha256=sha(deffile)))
    print(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "verify"])
    parser.add_argument("--state", type=Path)
    args = parser.parse_args()
    selected, groups = inputs()
    if args.mode == "prepare":
        require(args.state is None, "Preparation starts only at D122")
        prepare(selected, groups)
    else:
        require(args.state is not None, "Verification needs an output state")
        state = load(args.state)
        if args.state.resolve() == OUT/"state_out.json":
            check_def(Path(state["def"]), selected)
        db, block = db_at(Path(state["odb"]))
        print(check(block, selected, groups))
