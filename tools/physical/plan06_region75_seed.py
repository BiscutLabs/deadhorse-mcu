"""Prepare or check the D122 fixed sites for the region-75 placement trial."""
import argparse
from collections import Counter
import csv
import hashlib
from pathlib import Path
import re
import sys

import odb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan06_round2_prepare import ROOT, load, require, save, sha
from plan06_round2_regions import box, center, db_at, overlap
from plan06_round4_seed import cells, geometry, inside, rails, row_sites


BUILD = ROOT / "build/plan06"
PARENT = BUILD / "round4-input01/runs/place/02-odb-applydeftemplate/state_out.json"
GROUP = "p06_reset_75"
MAP = BUILD / "round4-seed01/nonusb.json"
REVIEW = BUILD / "third-review01/result.json"
CANDIDATE = BUILD / "region75-legal03/result.json"
SITES = Path(__file__).with_name("plan06_region75_sites.tsv")
CANDIDATE_HASH = "2d30bec0eacc6c7c826640f02f59a0b432c05b924ad26c6242a833e188237aac"
SITE_HASH = "306125fad7e6b508f32447dc1243143915c074828784c64291d5abdc81e5274f"
ORIENT = {"R0": "N", "MX": "FS"}


def original():
    require(sha(REVIEW) == "930fc7385cdea68898b7fb30063e94cdf34ce13ca2db5ac19fcf8b08f1f40c5d",
            "Unreviewed D119 parent")
    review = load(REVIEW)
    state = load(PARENT)
    require(sha(PARENT) == review["state_sha256"] and
            {k: sha(Path(v)) for k, v in state.items() if k != "metrics"} == review["views_sha256"],
            "Incorrect parent state or views")
    require(sha(MAP) == "013f53817ec39eedccf9946ef149fa53868530b579d469857570cea78344b142",
            "Incorrect regional constraints")
    return state, review


def approved_sites():
    text = SITES.read_text()
    require(hashlib.sha256(text.encode()).hexdigest() == SITE_HASH and sha(CANDIDATE) == CANDIDATE_HASH,
            "Unapproved D122 candidate")
    approved = load(CANDIDATE)["selected"]
    entries = list(csv.DictReader(text.splitlines(), delimiter="\t"))
    result = {r["instance"]: (int(r["x_dbu"]), int(r["y_dbu"]), r["orient"], r["row"]) for r in entries}
    require(len(entries) == len(result) == 33 and result == {
        n: (*v["bbox_dbu"][:2], v["orient"], v["row"]) for n, v in approved.items()},
        "Incorrect approved site, orientation, row or membership")
    return result


def expected_def_hash(parent, selected):
    """Hash the original DEF with exactly the approved edits, including unchanged nets and properties."""
    digest = hashlib.sha256()
    seen = Counter()
    section = None
    dropping = False
    with parent.open("rb") as stream:
        for line in stream:
            part = line.split(maxsplit=4)
            if part[:1] in ([b"GROUPS"], [b"REGIONS"]):
                section = part[0]
                require(part[1:] == [b"366", b";"], "Incorrect parent group/region count")
                line = line.replace(b"366", b"365", 1)
                seen[section] += 1
            elif part[:1] == [b"COMPONENTS"]:
                section = part[0]
            elif part[:1] == [b"END"]:
                require(not dropping, "Unterminated group or region")
                section = None
            elif section in (b"GROUPS", b"REGIONS") and part[:2] == [b"-", GROUP.encode()]:
                dropping = True
                seen[(section, GROUP)] += 1
            elif section == b"COMPONENTS" and part[:1] == [b"-"]:
                name = part[1].decode()
                if name in selected:
                    x, y, orient, _ = selected[name]
                    pattern = rb"\+ PLACED \( [0-9]+ [0-9]+ \) (?:N|FS) ;"
                    placement = f"+ FIXED ( {x} {y} ) {ORIENT[orient]} ;".encode()
                    line, count = re.subn(pattern, placement, line)
                    require(count == 1, "Unexpected original placement: " + name)
                    seen[name] += 1
            if dropping:
                dropping = not line.rstrip().endswith(b";")
            else:
                digest.update(line)
    required = Counter([b"GROUPS", b"REGIONS", (b"GROUPS", GROUP), (b"REGIONS", GROUP), *selected])
    require(not dropping and seen == required, "Incomplete original DEF projection")
    return digest.hexdigest()


def check(block, record, selected, expected, before_legalization):
    require(not block.findGroup(GROUP) and not block.findRegion(GROUP), "Target fence still exists")
    bounds, occupied, rows = geometry(block, GROUP, record, before_legalization)
    first = block.findInst(record["leaf"])
    sites = {(q[0], q[1], orient, row): (q, pitch)
             for q, orient, pitch, row in row_sites(first, bounds, rows)}
    distances = {}
    lx, ly = center(first)
    for name, site in selected.items():
        inst = block.findInst(name)
        require(inst and not inst.getGroup() and inst.getPlacementStatus() == "LOCKED" and
                inst.getMaster().getName() == expected[name]["master"] and
                inst.getOrient() == site[2] and rails(inst) == expected[name]["rails"],
                "Wrong lock, group, master, orientation or rails: " + name)
        require(site in sites, "Not a legal row site: " + name)
        q, pitch = sites[site]
        padded = (q[0]-2*pitch, q[1], q[2]+2*pitch, q[3])
        require(box(inst.getBBox()) == q and inside(padded, bounds) and
                not any(overlap(padded, obstacle) for obstacle in occupied), "Illegal padded placement: " + name)
        occupied.append(padded)
        if name != record["leaf"]:
            x, y = center(inst)
            distances[name] = abs(x-lx) + abs(y-ly)
    require(len(distances) == 32 and max(distances.values()) == 147840 <= record["max_distance_dbu"],
            "Fixed geometry changed or exceeds original distance limit")
    return distances


def prepare(out, selected):
    parent, review = original()
    db, block = db_at(Path(parent["odb"]))
    manifest = load(MAP)
    record = manifest.pop(GROUP)
    group = block.findGroup(GROUP)
    region = block.findRegion(GROUP)
    require(set(selected) == set(cells(record)) == {i.getName() for i in group.getInsts()} and
            region.getName() == group.getRegion().getName() == GROUP and region.getRegionType() == "EXCLUSIVE" and
            [list(box(r)) for r in region.getBoundaries()] == [record["bounds"]], "Wrong original fence")
    expected = {}
    for name, (x, y, orientation, _) in selected.items():
        inst = block.findInst(name)
        master = inst.getMaster().getName()
        require(inst.getPlacementStatus() == "PLACED" and master == "gf180mcu_fd_sc_mcu7t5v0__dffrnq_1",
                "Wrong original member: " + name)
        expected[name] = dict(master=master, rails=rails(inst))
        inst.setOrient(orientation)
        inst.setLocation(x, y)
        inst.setPlacementStatus("LOCKED")
    odb.dbGroup.destroy(group)
    odb.dbRegion.destroy(region)
    distances = check(block, record, selected, expected, False)
    odbfile, deffile = out / "chip_top.odb", out / "chip_top.def"
    odb.write_db(db, str(odbfile))
    odb.write_def(block, str(deffile))
    require(sha(deffile) == expected_def_hash(Path(parent["def"]), selected),
            "DEF changed outside the approved 33 placement fields and retired fence")
    read_db, read_block = db_at(odbfile)
    require(check(read_block, record, selected, expected, False) == distances, "Checkpoint readback changed")
    state = {**parent, "odb": str(odbfile), "def": str(deffile)}
    save(out/"state_out.json", state)
    save(out/"nonusb.json", manifest)
    save(out/"seed.json", dict(status="prepared", group=GROUP, candidate_sha256=CANDIDATE_HASH,
        sites_sha256=SITE_HASH, parent_state_sha256=sha(PARENT), parent_views_sha256=review["views_sha256"],
        parent_manifest_sha256=sha(MAP), odb_sha256=sha(odbfile), def_sha256=sha(deffile),
        state_sha256=sha(out/"state_out.json"), manifest_sha256=sha(out/"nonusb.json"),
        inherited_sha256={k: sha(Path(state[k])) for k in ("nl", "pnl", "json_h", "sdc")},
        source_sha256=sha(Path(__file__)), group_record=record, locked=expected, distances_dbu=distances,
        dbu_per_micron=block.getDbUnitsPerMicron()))
    print("Verified 33 legal locked placements and full DEF projection; 364 non-USB fences remain.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "verify"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--state", type=Path)
    parser.add_argument("--seed", type=Path)
    parser.add_argument("--before-legalization", action="store_true")
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(BUILD)
    out.mkdir(parents=True, exist_ok=False)
    selected = approved_sites()
    if args.mode == "prepare":
        require(not (args.seed or args.state or args.before_legalization), "prepare starts from the D119 parent")
        prepare(out, selected)
        return
    require(args.seed and args.state, "verify requires --seed and --state")
    for p in (args.seed, args.state):
        p.resolve().relative_to(BUILD)
    seed = load(args.seed)
    require(seed["candidate_sha256"] == CANDIDATE_HASH and seed["sites_sha256"] == SITE_HASH and
            seed["source_sha256"] == sha(Path(__file__)) and
            seed["group_record"] == load(MAP)[GROUP] and
            sha(args.seed.parent/"chip_top.odb") == seed["odb_sha256"], "Incorrect D122 seed")
    state = load(args.state)
    db, block = db_at(Path(state["odb"]))
    distances = check(block, seed["group_record"], selected, seed["locked"], args.before_legalization)
    save(out/"result.json", dict(status="verified", seed_sha256=sha(args.seed), checked_odb_sha256=sha(Path(state["odb"])),
        distances_dbu=distances, before_legalization=args.before_legalization))
    print("Verified all 33 fixed D122 sites and all 32 reset distances.")


if __name__ == "__main__":
    main()
