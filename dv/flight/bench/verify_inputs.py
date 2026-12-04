"""Bind the bench build to its verified base image and the actual flash initializer."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
PRODUCTS=ROOT/"build"
BITFILE=ROOT/"fpga/nexys-video/bringup/bitfile.py"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def snapshot(out, baseline, emissions=(), reloadable=False):
    """Identify immutable graft inputs while the base release is being checked."""
    files = [baseline]
    if reloadable:
        if len(emissions)!=1 or not (emissions[0]/"ReloadableStreamBench.sv").is_file():
            raise ValueError("Reloadable profile requires the combined external fixture")
        files.append(emissions[0]/"fixture-id.hex")
    else:
        files.extend([out/"bench-nor.hex",
                      *(out/"board-app"/name for name in ("slot-a.flash","app.elf","expected.json"))])
    for directory in emissions:
        sources = sorted(directory.glob("*.sv"))
        if not sources:
            raise ValueError(f"No emitted peer sources in {directory}")
        files.extend(sources)
    return {p.resolve().relative_to(PRODUCTS).as_posix(): digest(p) for p in files}


def verify(out, baseline, bit, runtime_ram=False, unified_sram=False, reloadable=False):
    for path in (out,baseline,bit):
        path.resolve().relative_to(PRODUCTS)
    subprocess.run([sys.executable,"-B",BITFILE,"verify",bit],check=True)
    release=json.loads(bit.with_suffix(".bit.json").read_text())
    if baseline.resolve()!=(PRODUCTS/release["checkpoint"]).resolve() or digest(baseline)!=release["checkpoint_sha256"]:
        raise ValueError("baseline checkpoint differs from the qualified bitstream receipt")
    qualification=json.loads((bit.parent/"qualification"/"result.json").read_bytes())
    base_kib=qualification.get("main_sram_kib", 16)
    if reloadable:
        if not unified_sram or runtime_ram or base_kib!=32:
            raise ValueError("Reloadable fixture requires the qualified 32 KiB unified SRAM base")
        if (out/"bench-nor.hex").exists() or (out/"board-app").exists():
            raise ValueError("Reloadable fixture must be built without an application image")
        return dict(baseline_sha256=digest(baseline),release_bit_sha256=digest(bit))
    app=out/"board-app"
    flash=app/"slot-a.flash"
    expected=json.loads((app/"expected.json").read_text())
    layout=expected.get("sram_layout")
    if unified_sram:
        if runtime_ram or base_kib != 32 or layout != "unified" or expected.get("main_sram_bytes") != 32768:
            raise ValueError("unified firmware requires a qualified 32 KiB main-memory implementation")
    elif base_kib != 16 or layout == "unified":
        raise ValueError("unified SRAM configuration mismatch")
    elif expected.get("main_sram_bytes") == 32768 and not runtime_ram:
        raise ValueError("firmware requires the upper 16 KiB runtime bank")
    raw=flash.read_bytes()
    if len(raw)!=65536 or hashlib.sha256(raw).hexdigest()!=expected["sha256"]:
        raise ValueError("wrong flash image")
    if (out/"bench-nor.hex").read_text().splitlines()!=[raw[i:i+4].hex() for i in range(0,len(raw),4)]:
        raise ValueError("flash initializer differs from the ABI image")
    return dict(baseline_sha256=digest(baseline),release_bit_sha256=digest(bit),
                firmware_flash_sha256=digest(flash),firmware_elf_sha256=digest(app/"app.elf"),
                hex_sha256=digest(out/"bench-nor.hex"))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("out","checkpoint","bit"): parser.add_argument(name,type=Path)
    parser.add_argument("--runtime-ram", action="store_true")
    parser.add_argument("--unified-sram", action="store_true")
    parser.add_argument("--reloadable", action="store_true")
    parser.add_argument("--snapshot", action="store_true", help="identify inputs only, without granting release")
    parser.add_argument("--emission", type=Path, action="append", default=[])
    a=parser.parse_args()
    result = (snapshot(a.out,a.checkpoint,a.emission,a.reloadable) if a.snapshot else
              verify(a.out,a.checkpoint,a.bit,a.runtime_ram,a.unified_sram,a.reloadable))
    print(json.dumps(result,indent=2,sort_keys=True))
