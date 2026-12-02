"""Install a GDS-backed POR LEF in a copy of a saved LibreLane state, before routing."""
import argparse
import json
from pathlib import Path
import shutil

import odb


INSTANCE = "i_chip_core.soc.por"
MASTER = "PorBrownoutMacro"


def pins(master):
    return sorted((m.getName(), m.getIoType(), m.getSigType()) for m in master.getMTerms())


def rails(master):
    shapes = []
    for term in master.getMTerms():
        if term.getSigType() not in ("POWER", "GROUND"):
            continue
        for pin in term.getMPins():
            for box in pin.getGeometry():
                shapes.append((term.getName(), box.getTechLayer().getName(),
                               box.xMin(), box.yMin(), box.xMax(), box.yMax()))
    return sorted(shapes)


def connections(inst):
    return sorted((t.getMTerm().getName(), t.getNet().getName() if t.getNet() else None)
                  for t in inst.getITerms())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state", required=True, type=Path)
    p.add_argument("--lef", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    state = json.loads(args.state.read_text())
    db = odb.dbDatabase.create()
    odb.read_db(db, state["odb"])
    block = db.getChip().getBlock()
    inst = block.findInst(INSTANCE)
    old = inst.getMaster()
    if old.getName() != MASTER or sum(i.getMaster().getName() == MASTER for i in block.getInsts()) != 1:
        raise ValueError("Expected one production POR instance")
    expected = connections(inst), inst.getOrigin(), inst.getOrient(), inst.getPlacementStatus()
    # OpenDB uses the file stem as the library name. Keep the production master name.
    path = out / "qualified_por.lef"
    shutil.copyfile(args.lef, path)
    new = odb.read_lef(db, str(path)).findMaster(MASTER)
    if not new or new.getLib().getName() == old.getLib().getName():
        raise ValueError("Expected a distinct POR library")
    if (old.getWidth(), old.getHeight(), pins(old), rails(old)) != (
            new.getWidth(), new.getHeight(), pins(new), rails(new)):
        raise ValueError("POR footprint, signal interface or supply access changed")
    if not inst.swapMaster(new):
        raise ValueError("OpenDB rejected POR master replacement")
    if expected != (connections(inst), inst.getOrigin(), inst.getOrient(), inst.getPlacementStatus()):
        raise ValueError("POR connections or placement changed")
    odb.dbMaster.destroy(old)
    odb.write_db(db, str(out / "chip_top.odb"))
    odb.write_def(block, str(out / "chip_top.def"))
    state.update(odb=str(out / "chip_top.odb"), **{"def": str(out / "chip_top.def")})
    (out / "state_out.json").write_text(json.dumps(state, indent=2) + "\n")


if __name__ == "__main__":
    main()
