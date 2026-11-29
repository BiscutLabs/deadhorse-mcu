"""Measure changes in Y extrema and density behavior from the saved D123 replay."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))  # OpenROAD -python entry

from plan06_round2_prepare import load, require, sha


def read_boxes(path):
    with path.open(newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            yield (r["dbnet_id"], r["net"], int(r["degree"]), int(r["ly"]), int(r["uy"]))


def analyze(run):
    receipt = load(run / "result.json")
    directory = run / "place"
    log = directory / "openroad-globalplacement.log"
    require(sha(log) == receipt["log_sha256"] ==
            "ece1b1f65525894a29f0ca3c6cb349adc8556b0656057b4f33f279ecc18ff7f4", "Wrong solver log")
    samples = [directory / "samples" / f"iter-{i}.tsv" for i in (498, 593)]
    for i, sample in zip(("498", "593"), samples):
        require(sha(sample) == receipt["snapshots_sha256"][i], "Changed box snapshot")
    counts = Counter()
    for early, late in zip(*(read_boxes(p) for p in samples), strict=True):
        require(early[:3] == late[:3], "Net identity/pin count mismatch")
        if early[2] == 0:
            continue
        dlo, dhi = late[3] - early[3], late[4] - early[4]
        counts["nonempty_nets"] += 1
        counts["lower_edge_signed_dbu"] += dlo
        counts["upper_edge_signed_dbu"] += dhi
        counts["height_change_dbu"] += dhi - dlo
        if dhi > dlo:
            counts["expanding"] += 1
            if dlo < 0 and dhi > 0:
                counts["expanding_both_edges_outward"] += 1
            elif dlo < 0:
                counts["expanding_lower_edge_only_outward"] += 1
            else:
                counts["expanding_upper_edge_only_outward"] += 1
    diagnostic_rows = {}
    calls = Counter()
    with log.open(encoding="utf-8") as f:
        for line in f:
            row = re.fullmatch(r"\s*(0|500|590)\s*\|\s*([\d.]+)\s*\|[^|]+\|"
                               r"\s*[-+\d.]+%\s*\|\s*([\d.e+-]+)\s*\|\s*", line)
            if row:
                diagnostic_rows[int(row[1])] = {"overflow": float(row[2]), "density_penalty": float(row[3])}
            for code in ("GPL-0040", "GPL-1005"):
                if line.startswith(f"[INFO {code}]"):
                    calls[code] += 1
    require(counts["height_change_dbu"] == 4461142704 and set(diagnostic_rows) == {0, 500, 590},
            "Saved span or iteration rows disagree")
    return dict(extrema=counts, top_level_rows=diagnostic_rows, routability_calls=calls["GPL-0040"],
                congestion_reports=calls["GPL-1005"])


def inspect_seed(path):
    import odb
    import klayout.db as kdb

    require(sha(path) == "8ddb5b37231254273efb86b27e08444f017760ce207a52f60140fc333e64510f",
            "Wrong placement seed")
    db = odb.dbDatabase.create()
    odb.read_db(db, str(path))
    block = db.getChip().getBlock()
    status = Counter(str(inst.getPlacementStatus()) for inst in block.getInsts())
    def box(rect):
        return kdb.Box(rect.xMin(), rect.yMin(), rect.xMax(), rect.yMax())

    rows, fixed, fences = kdb.Region(), kdb.Region(), kdb.Region()
    for row in block.getRows():
        rows.insert(box(row.getBBox()))
    for obstacle in block.getBlockages():
        fixed.insert(box(obstacle.getBBox()))
    for inst in block.getInsts():
        if inst.isFixed():
            fixed.insert(box(inst.getBBox()))
    for region in block.getRegions():
        for boundary in region.getBoundaries():
            fences.insert(box(boundary))
    available = rows - (fixed + fences)
    core = block.getCoreArea()
    middle = (core.yMin() + core.yMax()) // 2
    halves = {}
    for name, lo, hi in (("south", core.yMin(), middle), ("north", middle, core.yMax())):
        half = kdb.Region(kdb.Box(core.xMin(), lo, core.xMax(), hi))
        scale = block.getDbUnitsPerMicron()**2 * 1_000_000
        halves[name] = dict(core_mm2=half.area()/scale, fenced_mm2=(half & fences).area()/scale,
                            available_row_mm2=(half & available).area()/scale)
    originals, destinations, distances_324 = set(), set(), []
    count = 0
    for group in block.getGroups():
        region = group.getRegion()
        if not region:
            continue
        boxes = list(region.getBoundaries())
        x0, x1 = min(b.xMin() for b in boxes), max(b.xMax() for b in boxes)
        y0, y1 = min(b.yMin() for b in boxes), max(b.yMax() for b in boxes)
        target = (x1 - (x1-x0)//2, y1 - (y1-y0)//2)
        for inst in group.getInsts():
            if inst.isFixed():
                continue
            b = inst.getBBox()
            require(any(r.xMin() <= b.xMin() and r.yMin() <= b.yMin() and
                        b.xMax() <= r.xMax() and b.yMax() <= r.yMax() for r in boxes),
                    "Seed cell outside fence: " + inst.getName())
            center = ((b.xMin()+b.xMax())//2, (b.yMin()+b.yMax())//2)
            count += 1
            originals.add(center)
            destinations.add(target)
            if group.getName() == "p06_reset_324":
                distances_324.append(abs(center[0]-target[0]) + abs(center[1]-target[1]))
    return dict(status_counts=status, default_region_geometry=halves,
                contained_fenced_movables=count, seed_centers=len(originals),
                initial_placement_centers=len(destinations),
                region_324_median_displacement_um=median(distances_324)/block.getDbUnitsPerMicron())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("saved_run", type=Path)
    parser.add_argument("--seed-odb", type=Path, help="Inspect original coordinates using OpenROAD -python")
    args = parser.parse_args()
    result = analyze(args.saved_run)
    if args.seed_odb:
        result["seed"] = inspect_seed(args.seed_odb)
    print(json.dumps(result, indent=2))
