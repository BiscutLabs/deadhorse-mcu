"""Relink the actual integrated fixed image with candidate state using the target ABI."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FIRMWARE = ROOT / "sw/flight/resource-proof"
SYMBOLS = ["assist", "waypoints", "fixes", "fence", "crsf_scratch", "ubx_scratch", "telemetry_pages"]
FLAGS = ["-march=rv32imfc_zicsr", "-mabi=ilp32f", "-Os", "-ffreestanding", "-fno-builtin",
         "-ffunction-sections", "-fdata-sections", "-fstack-usage", "-ffp-contract=off",
         "-msmall-data-limit=0", "-msave-restore"]
GCC = "riscv64-unknown-elf-gcc"


def measure(base, out, unified=False):
    objects = [base/(src+".o") for src in ("io-start","io-workload","control_step","control_init",
                                           "io-bmi-startup","bmi2","bmi270")]
    results = {}
    cases = (("baseline", "full-low", "unified-baseline", "unified-candidate") if unified else
             ("baseline", "assist-low", "full-low", "full-upper", "controller-upper", "upper-disallowed"))
    for case in cases:
        folder = out/case
        folder.mkdir()
        extra = []
        upper = case in ("full-upper", "controller-upper", "upper-disallowed")
        inputs = list(objects)
        if case == "controller-upper":
            # Compare placement only, retaining every original control and startup function.
            inputs[1] = folder/"io-workload-upper.o"
            subprocess.run(["riscv64-unknown-elf-objcopy", "--rename-section",
                            ".bss.controller=.fpga_runtime.controller", objects[1], inputs[1]], check=True)
        used = [] if case in ("baseline", "unified-baseline") else SYMBOLS[:1] if case == "assist-low" else SYMBOLS
        if used:
            candidate = folder/"state.o"
            subprocess.run([GCC, *FLAGS, *(["-DUSE_UPPER"] if upper else []),
                            "-c", FIRMWARE/"bench/capacity_layout.c", "-o", candidate], check=True)
            extra = [candidate, *["-Wl,-u,"+s for s in used]]
        elf = folder/"app.elf"
        command = [GCC, *FLAGS, "-nostdlib", "-Wl,--gc-sections,--defsym,f01_integrated=1",
                   *(["-Wl,--defsym,f01_unified_ram=1"] if case.startswith("unified-") else []),
                   *(["-Wl,--defsym,f01_runtime_ram=1"] if upper and case!="upper-disallowed" else []),
                   "-T", FIRMWARE/"io.ld", "-Wl,-Map="+str(folder/"app.map"),
                   *inputs, *extra, "-lgcc", "-o", elf]
        link = subprocess.run(command, capture_output=True, text=True)
        (folder/"link.log").write_text(link.stderr)
        if case in ("full-low", "upper-disallowed"):
            error = "F01 application SRAM margin" if case == "full-low" else "upper data requires FW14 FPGA"
            if link.returncode == 0 or error not in link.stderr:
                raise ValueError(f"{case}: expected linker to reject {error}")
            results[case] = {"rejected": error}
            continue
        link.check_returncode()
        symbols = subprocess.check_output(["riscv64-unknown-elf-nm", "-S", elf], text=True).splitlines()
        lower = next(int(row.split()[0],16) for row in symbols if row.endswith(" __app_used"))
        if case == "controller-upper":
            used = [*used, "controller"]
        layout = {cols[3]: dict(address=hex(int(cols[0],16)), bytes=int(cols[1],16))
                  for row in symbols if len(cols:=row.split())==4 and cols[3] in used}
        if set(layout) != set(used):
            raise ValueError("missing retained candidate object")
        if any(not (0x20004000 <= int(v["address"],16) and int(v["address"],16)+v["bytes"] <= 0x20008000)
                   for v in layout.values() if upper):
            raise ValueError("candidate outside upper bank")
        binary = folder/"app.bin"
        subprocess.run(["riscv64-unknown-elf-objcopy", "-O", "binary", "-R", ".imu_config", "-R",
                        ".controller_template", elf, binary], check=True)
        same = binary.read_bytes() == (base/"app.bin").read_bytes()
        if case in ("baseline", "unified-baseline", "full-upper") and not same:
            raise ValueError("baseline executable differs from the measured input image")
        budget = 30720 if case.startswith("unified-") else 14336
        if lower+960 > budget or any(int(item["address"],16)+item["bytes"] > 0x20000000+budget
                                     for item in layout.values() if not upper):
            raise ValueError("unified application placement exceeds budget")
        results[case] = dict(application_budget_bytes=budget, lower_bytes=lower, lower_spare_after_reserve=budget-960-lower,
                             upper_bytes=sum(v["bytes"] for v in layout.values()) if upper else 0,
                             layout=layout, original_load_image=same)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--unified", action="store_true", help="compare contiguous 14/30 KiB app links with identical inputs")
    args = parser.parse_args()
    base, out = (p.resolve() for p in (args.base,args.output))
    for path in (base,out):
        path.relative_to(ROOT/"build")
    out.mkdir(parents=True, exist_ok=False)
    result = dict(input_sha256=hashlib.sha256((base/"app.elf").read_bytes()).hexdigest(),
                  compiler=subprocess.check_output([GCC,"--version"],text=True).splitlines()[0],
                  object_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(base.glob("*.o"))},
                  cases=measure(base,out,args.unified))
    (out/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
