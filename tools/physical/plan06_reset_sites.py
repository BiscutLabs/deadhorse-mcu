"""Find padded reset-cell sites in the archived D122 ODB without editing the database."""
import argparse
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan06_round2_prepare import ROOT, load, require, save, sha
from plan06_round2_regions import box, db_at, overlap
from plan06_round4_seed import cells, inside, rails


SEED = ROOT / "build/plan06/d122-seed01"
ODB_SHA = "8ddb5b37231254273efb86b27e08444f017760ce207a52f60140fc333e64510f"
MAP_SHA = "0df8f9f380400bcef49ed6b171c937f737879ca81d5bfd5c1e6feeec611bad28"
PAD = 2  # Sites on each side, as in D122.


def ceil_div(n, d):
    return -(-n // d)


def measure(out):
    odb_file, manifest = SEED / "chip_top.odb", SEED / "nonusb.json"
    require(sha(odb_file) == ODB_SHA and sha(manifest) == MAP_SHA, "D122 source mismatch")
    db, block = db_at(odb_file)
    groups = load(manifest)
    selected = {name for group in groups.values() for name in cells(group)}
    boxes = {r.getName(): box(r.getBoundaries()[0]) for r in block.getRegions()}
    require(boxes.keys() == set(groups) | {"t44_usb"}, "Region inventory mismatch")
    for name, group in groups.items():
        bounds = tuple(group["bounds"])
        require(bounds == boxes[name] and
                all(not overlap(bounds, rect) for other, rect in boxes.items() if other != name),
                "Fence geometry changed or overlaps another region")
        require({i.getName() for i in block.findGroup(name).getInsts()} == set(cells(group)),
                "Group members differ")

    rows = list(block.getRows())
    site = rows[0].getSite()
    pitch, height = rows[0].getSpacing(), site.getHeight()
    x0, y0, x1, y1 = box(block.getCoreArea())
    nx, ny = (x1-x0)//pitch, (y1-y0)//height
    available = [bytearray(nx) for _ in range(ny)]
    orientations = {}
    for row in rows:
        x, y, X, Y = box(row.getBBox())
        j, i = (y-y0)//height, (x-x0)//pitch
        orient = row.getOrient()
        require(row.getSite().getName() == site.getName() and row.getSpacing() == pitch and
                row.getDirection() == "HORIZONTAL" and orient in ("R0", "MX") and
                (x-x0)%pitch == (y-y0)%height == 0 and Y-y == height and
                X-x == row.getSiteCount()*pitch and 0 <= j < ny and 0 <= i <= nx-row.getSiteCount() and
                orientations.setdefault(j, orient) == orient, "Unsupported production row")
        available[j][i:i+row.getSiteCount()] = b"\x01" * row.getSiteCount()

    def reserve(rect):
        x, y, X, Y = rect
        a, b = max(0, (x-x0)//pitch), min(nx, ceil_div(X-x0, pitch))
        if a < b:
            for j in range(max(0,(y-y0)//height), min(ny,ceil_div(Y-y0,height))):
                available[j][a:b] = bytes(b-a)

    for blockage in block.getBlockages():
        reserve(box(blockage.getBBox()))
    prior_locks = set(load(SEED/"seed.json")["locked"]) | set(load(SEED.parent/"round4-seed01/seed.json")["placements"])
    require(len(prior_locks) == 40 and prior_locks.isdisjoint(selected), "Unexpected prior lock inventory")
    for inst in block.getInsts():
        if inst.getName() not in selected and inst.isPlaced():
            x, y, X, Y = box(inst.getBBox())
            halo = PAD*pitch if inst.getName() in prior_locks else 0
            reserve((x-halo, y, X+halo, Y))

    result, sites = {}, {}
    for name, group in groups.items():
        bounds = group["bounds"]
        lo = ceil_div(bounds[0]-x0, pitch)
        hi = (bounds[2]-x0)//pitch
        strips = range(ceil_div(bounds[1]-y0, height), (bounds[3]-y0)//height)
        members = cells(group)
        before = sum(available[j].count(1,lo,hi) for j in strips)
        chosen, centers, movement, padded_sites = {}, {}, [], 0
        for member in members:
            inst = block.findInst(member)
            master = inst.getMaster()
            x, y, X, Y = box(inst.getBBox())
            require(inst.getPlacementStatus() == "PLACED" and inside((x,y,X,Y),bounds) and
                    master.getSite().getName() == site.getName() and master.getHeight() == Y-y == height and
                    master.getWidth() == X-x and (X-x)%pitch == 0 and
                    rails(inst) == {"VDD":"VDD","VNW":"VDD","VPW":"VSS","VSS":"VSS"},
                    "Unexpected member: " + member)
            width = (X-x)//pitch + 2*PAD
            # Nearest padded site to the saved cell, with deterministic ties.
            ideal = (x-x0 + pitch//2)//pitch - PAD
            options = []
            for j in strips:
                for run in re.finditer(b"\x01+", available[j][lo:hi]):
                    left, right = lo+run.start(), lo+run.end()-width
                    if left <= right:
                        k = max(left, min(ideal, right))
                        target_x, target_y = x0+(k+PAD)*pitch, y0+j*height
                        options.append((abs(target_x-x)+abs(target_y-y), j, k))
            require(options, "No padded site for " + name + "/" + member)
            move, j, k = min(options)
            available[j][k:k+width] = bytes(width)
            a, b = x0+(k+PAD)*pitch, y0+j*height
            chosen[member] = [a, b, orientations[j]]
            centers[member] = (a+(X-x)//2, b+height//2)
            movement.append(move)
            padded_sites += width
        lx, ly = centers[group["leaf"]]
        far = max(abs(x-lx)+abs(y-ly) for x,y in centers.values())
        after = sum(available[j].count(1,lo,hi) for j in strips)
        require(far <= group["max_distance_dbu"] and before-after == padded_sites == group["padded_cell_sites"],
                "Distance/area mismatch: " + name)
        result[name] = dict(members=len(chosen), clear_sites=after, padded_sites=padded_sites,
                            worst_distance_dbu=far, limit_dbu=group["max_distance_dbu"],
                            max_move_dbu=max(movement), total_move_dbu=sum(movement))
        sites[name] = chosen
    # Compare a pilot including the three previous guard regions and the
    # congestion-inflation region. 0.25 mm² is a sizing example, not a limit.
    pilot = [f"p06_reset_{i}" for i in (69, 200, 286, 324)]
    units = block.getDbUnitsPerMicron()
    target_dbu2 = 250_000 * units**2
    total_sites = sum(result[n]["clear_sites"] for n in pilot)
    remaining = sorted(result.keys() - set(pilot),
                       key=lambda n: (-result[n]["clear_sites"], int(n.rsplit("_", 1)[1])))
    for name in remaining:
        if total_sites*pitch*height >= target_dbu2:
            break
        pilot.append(name)
        total_sites += result[name]["clear_sites"]
    out.mkdir(parents=True, exist_ok=False)
    save(out/"sites.json", sites)
    save(out/"result.json", dict(source_sha256=ODB_SHA, manifest_sha256=MAP_SHA, sites_sha256=sha(out/"sites.json"),
                                 dbu_per_micron=units, site_pitch=pitch, site_height=height,
                                 pilot_groups=pilot, pilot_clear_sites=total_sites, groups=result))
    print(len(sites), "groups;", len(selected), "members;", sum(v["clear_sites"] for v in result.values()),
          "unoccupied sites after padding")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    out = parser.parse_args().output.resolve()
    out.relative_to(ROOT/"build")
    measure(out)
