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


def verify(out, baseline, bit):
    for path in (out,baseline,bit):
        path.resolve().relative_to(PRODUCTS)
    subprocess.run([sys.executable,"-B",BITFILE,"verify",bit],check=True)
    release=json.loads(bit.with_suffix(".bit.json").read_text())
    if baseline.resolve()!=(PRODUCTS/release["checkpoint"]).resolve() or digest(baseline)!=release["checkpoint_sha256"]:
        raise ValueError("baseline checkpoint differs from the qualified bitstream receipt")
    app=out/"board-app"
    flash=app/"slot-a.flash"
    expected=json.loads((app/"expected.json").read_text())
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
    a=parser.parse_args()
    print(json.dumps(verify(a.out,a.checkpoint,a.bit),indent=2))
