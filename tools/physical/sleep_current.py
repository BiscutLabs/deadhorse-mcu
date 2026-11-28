"""PLAN06 retained deep sleep at TT, 25 C. Sum known terms and expose all omissions."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.timing.usb_boundary import groups

STD = "gf180mcu_fd_sc_mcu7t5v0"
IO = "gf180mcu_fd_io"
CORNER = "tt_025C_3v30"
VOLTAGE = 3.3
ANALOG = {
    "lf-mim-characterize09": "7820d944274080cfbf500ad8c31037c50fe38ee309104df6a6fa07b3264d24fa",
    "por-monitor02-cutoff-low": "5fb3e9cca7e485afabf0c317dc6d587f95da3b5d42c0ef72079e767fee149f40",
    "por-monitor02-cutoff-high": "6b5d3f7a57c705a93f1ea4f402582d25bc6bd7d2952caf2f86ccd4c86de01581",
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, explanation):
    if not condition:
        raise ValueError(explanation)


def checked_inventory(directory):
    receipt = json.loads((directory / "inventory.json").read_bytes())
    path = directory / "instances.tsv"
    require(sha(path) == receipt["rows_sha256"], "Changed per-instance inventory")
    require(sha(Path(__file__).with_name("sleep_inventory.py")) ==
            receipt["inputs"]["tools/physical/sleep_inventory.py"], "Changed inventory method")
    counts = Counter()
    rails = defaultdict(Counter)
    last = ""
    with path.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            name = row["instance"]
            require(name > last, "Duplicate or unsorted physical instance")
            last = name
            master = row["master"]
            counts[master] += 1
            rails[master][row["rail_signature"]] += 1
            for pair in row["rail_signature"].split(",") if row["rail_signature"] else []:
                pin, net = pair.split("=")
                pin = pin.upper()
                expected = "VDD" if pin in ("VDD", "DVDD", "VNW") else "VSS" if pin in ("VSS", "DVSS", "VPW") else None
                require(net == expected, f"Unexpected physical rail {name}.{pin} = {net}")
    require(counts == receipt["counts"] and rails == receipt["rails"]
            and sum(counts.values()) == receipt["instances"], "Instance/rail counts disagree")
    return receipt, counts


def values(body):
    # Match PLAN05's equal weighting of characterized conditional states.
    rows = []
    fallback = []
    for _, group in groups(body, "leakage_power"):
        rail = re.search(r'related_pg_pin\s*:\s*"([^"]+)"', group)
        require(not rail or rail[1] == "VDD", "Unexpected supply in leakage group")
        v = float(re.search(r'\bvalue\s*:\s*"?([\deE.+-]+)', group)[1])
        (rows if re.search(r'\bwhen\s*:', group) else fallback).append(v)
    states = rows or fallback
    if not states:
        scalar = re.search(r'\bcell_leakage_power\s*:\s*([\deE.+-]+)', body)
        if scalar:
            states = [float(scalar[1])]
    if not states:
        return None
    require(min(states) >= 0, "Negative library leakage")
    return [min(states), sum(states)/len(states), max(states)]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inventory", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    start = time.time()
    folder, out = (p.resolve() for p in (args.inventory, args.output))
    for directory in (folder, out):
        directory.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    inputs = {}

    def bind(path, expected=None):
        h = sha(path)
        require(expected is None or expected == h, f"Changed input {path}")
        inputs[str(path.relative_to(ROOT))] = h
        return path

    def read(path, expected=None):
        return json.loads(bind(path, expected).read_bytes())

    inventory, counts = checked_inventory(folder)
    bind(folder / "inventory.json")
    bind(folder / "instances.tsv", inventory["rows_sha256"])
    lock = read(ROOT / "phys/gf180-ws-1x1/pdk-lock.json")
    pdk = ROOT / lock["root"]
    rows = {}
    for library in (STD, IO):
        rel = Path("libs.ref") / library / "lib" / f"{library}__{CORNER}.lib"
        path = pdk / rel
        if library == STD:
            bind(path, lock["files"][path.name])
        else:
            archive = pdk.parent / (library + ".tar.zst")
            bind(archive, lock["archives"][archive.name]["sha256"])
            member = (Path("gf180mcuD") / rel).as_posix()
            contents = subprocess.check_output(["tar", "-xOf", str(archive), member])
            bind(path, hashlib.sha256(contents).hexdigest())
        text = path.read_text()
        require(re.search(r'leakage_power_unit\s*:\s*(?:"1uW"|1uW)\s*;', text), "Wrong power unit")
        for name, body in groups(text, "cell"):
            if name in counts:
                rows[name] = values(body)
    sram = read(ROOT / "hw/vendor/gf180_sram/gf180_sram.lock.json")
    for macro in (sram["macro"], sram["retained_macro"]):
        rel = f"cells/{macro}/{macro}__{CORNER}.lib"
        body = bind(ROOT / "build/vendor/gf180_sram" / rel, sram["files"][rel]).read_text()
        require(re.search(r'leakage_power_unit\s*:\s*"1mW"', body), "Wrong SRAM unit")
        value = float(re.search(r'\bcell_leakage_power\s*:\s*([\deE.+-]+)', body)[1]) * 1000
        rows[macro] = [value]*3

    by_master = {}
    unknown = {}
    totals = defaultdict(lambda: [0., 0., 0.])
    for name, n in sorted(counts.items()):
        power = rows.get(name)
        if power is None:
            unknown[name] = n
            continue
        bucket = "logic" if name.startswith(STD+"__") else "pad_one_state" if name.startswith(IO+"__") else "sram_proxy"
        current = [v*n/VOLTAGE for v in power]
        for i,v in enumerate(current):
            totals[bucket][i] += v
        by_master[name] = dict(count=n, bucket=bucket, estimated_uA=current)
    require(all(sum(totals[k]) > 0 for k in ("logic", "pad_one_state", "sram_proxy")), "Empty power category")
    require(sum(r["count"] for r in by_master.values()) + sum(unknown.values()) == inventory["instances"],
            "Some instances omitted")
    analog = {}
    for name, h in ANALOG.items():
        case = ROOT / "build/t43" / name
        d = read(case/"result.json", h)
        for f in ("case.spice", "wave.txt", "dut.spice"):
            bind(case/f, d["artifacts"][f])
        analog[name] = d["measurement"]
    lf_uA = analog["lf-mim-characterize09"]["current_na"]/1000
    subtotal = [sum(t[i] for t in totals.values()) + lf_uA for i in range(3)]
    baseline = read(ROOT/"build/plan05/t36-timing03/block-area-leakage.json",
                    "7fb639d0721aaef4cf4552203f87bc28a8c8c2934661be837482b1ef0b1a236b")
    for source in [Path(__file__), ROOT/"tools/timing/usb_boundary.py"]:
        bind(source)
    result = dict(scope=inventory["scope"], qualification="partial estimate; R-PWR-3 remains unqualified",
                  started_unix=start, ended_unix=time.time(), inputs=inputs,
                  physical_instances=inventory["instances"], physical_master_rows=by_master,
                  unmodelled_physical_instances=unknown, estimated_uA_by_category=dict(totals),
                  selected_lf_diagnostic_uA=lf_uA,
                  raw_por_monitor_diagnostics_at_3v60_uA={n: d["supply_current_a"]*1e6 for n,d in analog.items() if n.startswith("por-")},
                  estimated_known_terms_uA=subtotal, residual_to_50_uA=[50-i for i in subtotal],
                  plan05_digital_sram_only_uA=baseline["corners"][CORNER]["powered_digital_sram_uA_min_mean_max_estimated"],
                  unknown_terms=["AON clock tree, timer/watchdog and retained lite idle switching and SRAM accesses",
                                 "complete POR including its monitor at 3.3 V, internal timebase and qualifier",
                                 "LF-current change with actual clock load versus the T43 flat-C fixture",
                                 "pad input state, external bias/pulls, driven loads, ESD and physical-only cells without leakage data"],
                  excluded_system_terms=["external oscillator standby, regulator and radio are board loads"])
    (out/"result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(inventory["scope"], "estimated known terms uA", subtotal, "unallocated uA", result["residual_to_50_uA"])


if __name__ == "__main__":
    main()
