"""Build the fixed-point physical-board payload with the ordinary ABI3 directory."""
from pathlib import Path
import sys
import hashlib
import argparse
import json
import subprocess

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from io_measure import application, ROOT, CONTROL

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rx-after-start",action="store_true")
    args=parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    app = out / "board-app"
    defines = ["BOARD_OBSERVE"]
    if args.rx_after_start:
        defines.append("ARM_AFTER_START")
    symbols = application(app, "fixed", "per-request", defines)
    image = (app / "slot-a.flash").read_bytes()
    (out / "bench-nor.hex").write_text("".join(image[i:i+4].hex()+"\n" for i in range(0,len(image),4)))
    # Native replay of the historical control workload on the identical six inputs.
    exe = app / "reference"
    subprocess.run(["gcc", "-Os", "-ffp-contract=off", "-I"+str(app), "-I"+str(CONTROL/"src"),
                    HERE/"reference.c", CONTROL/"src/control_step.c", CONTROL/"src/control_init.c",
                    "-o", exe], check=True)
    result=dict(profile="fixed", rx_after_start=args.rx_after_start, allocation=symbols["__app_used"],
                sha256=hashlib.sha256(image).hexdigest(),
                digest=int(subprocess.check_output([exe], text=True).strip()))
    (app / "expected.json").write_text(json.dumps(result,indent=2)+"\n")
    print(result)
