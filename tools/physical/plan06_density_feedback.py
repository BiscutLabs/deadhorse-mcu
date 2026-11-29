"""Compare region 286 and the density update in archived incremental placements."""
import hashlib
from pathlib import Path
from statistics import median

from plan06_gpl_decode import DEBUG, FIELDS, FINISHED, INIT, PERIODIC, require


BUILD = Path(__file__).resolve().parents[2] / "build/plan06"
LOGS = {
    "d124": "ee5fdf06cc15357d492d70fbfa189c9899b8d9674413dadad5e16f4ce0ee2b2a",
    "d125": "9f43f0da62b9df12ae94a895617a70c6fe870603c7d81e50dda5f6da30f6f74e",
    "d126": "6d423ac23ea0edba61ca62417828315874c21a18950533e8315b5de202229d68",
}
TOP, REGION = "Top-level", "p06_reset_286"


def samples(logfile, expected_hash):
    data = logfile.read_bytes()
    require(hashlib.sha256(data).hexdigest() == expected_hash, "Different placement log")
    roster = {}
    rows = []
    for line in data.decode().splitlines():
        if match := INIT.fullmatch(line):
            roster[match[1]] = True
        elif match := FINISHED.fullmatch(line):
            roster[match[1]] = False
        elif line.startswith("[DEBUG GPL-np] NumBackTrak:"):
            active = iter(name for name in roster if roster[name])
            field_index = 0
            rows.append({})
        elif match := PERIODIC.fullmatch(line):
            require(int(match[1]) == len(rows) - 1, "Iteration mismatch")
            anchor = match[3] or TOP
        elif match := DEBUG.fullmatch(line):
            field, value = match.groups()
            require(field == FIELDS[field_index], "Unexpected debug field")
            if field_index == 0:
                name = next(active)
                if (len(rows) - 1) % 10 == 0:
                    require(name == anchor, "Region order differs from named periodic sample")
                if name in (TOP, REGION):
                    rows[-1][name] = {}
            if name in (TOP, REGION):
                rows[-1][name][field] = int(value) if "HPWL" in field else float(value)
            field_index = (field_index + 1) % len(FIELDS)
    require(all(row[TOP]["NewHPWL"] == row[REGION]["NewHPWL"] for row in rows),
            "Per-region rows disagree on chip HPWL")
    return rows


def report(trial, rows):
    # Both archives finish routability inflation before the native minimum starts at 51.
    minimum = min(range(51, len(rows)), key=lambda i: rows[i][REGION]["Overflow"])
    floor = rows[minimum][REGION]["Overflow"]
    reference = rows[minimum][REGION]["NewHPWL"]
    after_min = range(minimum + 1, len(rows))
    wire_crossing = next((i for i in after_min if rows[i][TOP]["NewHPWL"] > reference * 1.2), None)
    rise_crossing = next((i for i in after_min if rows[i][REGION]["Overflow"] - floor >= .02), None)
    print(trial, "region minimum / first local rise / first wire crossing:", minimum, rise_crossing, wire_crossing)
    print("iteration, top overflow, region overflow, local rise, chip HPWL (DBU), chip growth (%)")
    for i in sorted({minimum, 337, 373, 374, len(rows) - 1}):
        top, local = rows[i][TOP], rows[i][REGION]
        hpwl = top["NewHPWL"]
        print(i, top["Overflow"], local["Overflow"], round(local["Overflow"] - floor, 6),
              hpwl, round(100 * (hpwl / reference - 1), 3))
    late = [row[TOP] for row in rows[201:375]]
    deltas = [r["NewHPWL"] - r["PreviousHPWL"] for r in late]
    print("201-374 positive steps / median delta (DBU) / median penalty multiplier:",
          sum(d > 0 for d in deltas), median(deltas), median(r["PhiCoef"] for r in late))
    i = next(i for i in range(201, len(rows)) if rows[i][TOP]["Overflow"] <= .71)
    print("first post-200 top overflow <= 0.71: iteration / chip HPWL (DBU)", i, rows[i][TOP]["NewHPWL"])


if __name__ == "__main__":
    for trial, digest in LOGS.items():
        report(trial, samples(BUILD / f"{trial}-placement01/place/openroad-globalplacement.log", digest))
