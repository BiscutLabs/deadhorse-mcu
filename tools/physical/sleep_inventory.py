"""Inventory every OpenDB instance and its supply connections for the PLAN06 current estimate."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import time

import odb

ROOT = Path(__file__).resolve().parents[2]


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--round2", type=Path, help="Actual Round 2 execution output")
    mode.add_argument("--t45-fixture", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    start = time.time()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    inputs = {}

    def bind(path, expected=None):
        result = sha(path)
        if expected is not None and result != expected:
            raise ValueError(f"Changed input {path}")
        inputs[str(path.relative_to(ROOT))] = result
        return result

    def load(path):
        bind(path)
        return json.loads(path.read_bytes())

    if args.round2:
        run = args.round2.resolve()
        token = load(ROOT / "build/plan06/round2-flow-started.json")
        if token["round"] != 2 or Path(token["output"]).resolve() != run:
            raise ValueError("Round 2 token does not match output")
        floor, = (row for row in load(run / "commands.json") if row["step"] == "floor")
        cfg = Path(floor["command"][floor["command"].index("--config")+1])
        prepared = cfg.parent / "prepared.json"
        bind(prepared, token["prepared"])
        bind(cfg, json.loads(prepared.read_bytes())["artifacts"]["config.json"])
        routed, = (cfg.parent / "runs/detailed-route-and-extract").glob("*-openroad-rcx/state_out.json")
        rcx = load(routed)
        handoff = load(run / "routed-netlist-sdf.json")
        for group in ("odb", "nl", "spef"):
            if not handoff[group]:
                raise ValueError("Missing extraction evidence " + group)
            for record in handoff[group].values():
                bind(Path(record["path"]), record["sha256"])
        for kind in ("odb", "nl"):
            if handoff[kind]["file"]["path"] != rcx[kind]:
                raise ValueError("Routed handoff differs from original extraction " + kind)
        if {key: info["path"] for key, info in handoff["spef"].items()} != rcx["spef"]:
            raise ValueError("Routed handoff SPEFs differ from original extraction")
        path = Path(handoff["odb"]["file"]["path"])
        kind = "routed"
    else:
        base = ROOT / "build/t45/compact-short-root03"
        path = base / "chip_top.odb"
        bind(path, load(base / "result.json")["odb_sha256"])
        kind = "post_cts_fixture"
    db = odb.dbDatabase.create()
    odb.read_db(db, str(path))
    block = db.getChip().getBlock()
    if block.getName() != "chip_top":
        raise ValueError("Expected production chip_top")
    wires = sum(n.getWire() is not None for n in block.getNets())
    if kind == "routed" and not wires:
        raise ValueError("Claimed routed ODB has no routed wires")
    counts = Counter()
    rails = {}
    path_to_rows = out / "instances.tsv"
    with path_to_rows.open("w") as f:
        f.write("instance\tmaster\trail_signature\n")
        for inst in sorted(block.getInsts(), key=lambda i: i.getName()):
            name = inst.getMaster().getName()
            pg = []
            for iterm in inst.getITerms():
                mterm = iterm.getMTerm()
                role = mterm.getSigType()
                if role in ("POWER", "GROUND"):
                    net = iterm.getNet()
                    pg.append(f"{mterm.getName()}={net.getName() if net else 'UNCONNECTED'}")
            signature = ",".join(sorted(pg))
            counts[name] += 1
            rails.setdefault(name, Counter())[signature] += 1
            f.write(f"{inst.getName()}\t{name}\t{signature}\n")
    if any(c != sum(rails[m].values()) for m, c in counts.items()):
        raise ValueError("Lost a supply connection inventory")
    for macro in ("LfRcMacro", "PorBrownoutMacro"):
        if rails.get(macro) != {"vdd=VDD,vss=VSS": 1}:
            raise ValueError(f"Unverified {macro} rails: {rails.get(macro)}")
    for cell, count in (("sram1024x8m8wm1", 16), ("sram512x8m8wm1", 4)):
        master = "gf180mcu_ocd_ip_sram__" + cell
        if rails.get(master) != {"VDD=VDD,VSS=VSS": count}:
            raise ValueError(f"Unverified {master} inventory/rails: {rails.get(master)}")
    # These are the actual selected macro geometries; electrical measurements
    # below them remain component diagnostics.
    abstracts = ROOT / "build/t43/analog-abstract09"
    views = load(abstracts / "provenance.json")["artifacts"]
    for macro in ("LfRcMacro", "PorBrownoutMacro"):
        for suffix in ("gds", "lef"):
            name = f"{macro}.{suffix}"
            bind(abstracts / name, views[name])
    if sha(path) != inputs[str(path.relative_to(ROOT))]:
        raise ValueError("ODB changed during collection")
    bind(Path(__file__))
    result = dict(scope=kind, started_unix=start, ended_unix=time.time(), odb=str(path),
                  inputs=inputs, wired_nets=wires, instances=sum(counts.values()),
                  counts=dict(sorted(counts.items())), rails=rails, rows_sha256=sha(path_to_rows))
    (out / "inventory.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{kind}: {sum(counts.values())} cells including physical-only instances")


if __name__ == "__main__":
    main()
