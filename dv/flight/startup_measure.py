"""F01 placement and execution of the historical hard-float startup workload."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
FIRMWARE = ROOT / "sw/flight/resource-proof"
sys.path.insert(0, str(ROOT / "tools/spikes/s3_memory"))
from firmware import HISTORICAL, PREFIX, SOURCE, Runner, sha


def check_stack(trace, symbols):
    top, bottom = symbols["__stack_top"], symbols["__stack_bottom"]
    lowest = top
    active = False
    sp_field = re.compile(rb"\bx2/sp\s+([0-9a-f]+)")
    required = {symbols[name]: name for name in ("bmi270_init", "run_hot_loop", "trap_entry")}
    reached = set()
    with trace.open("rb") as stream:
        for line in stream:
            if line.lstrip().startswith(b"pc "):
                pc = int(line.split()[1], 16)
                if pc in required:
                    reached.add(required[pc])
            elif b"x2/sp" in line:
                sp = int(sp_field.search(line)[1], 16)
                active |= sp == top
                if active:
                    if not bottom <= sp <= top:
                        raise ValueError(f"stack outside reserved space: {sp:#x}")
                    lowest = min(lowest, sp)
    if not active or reached != set(required.values()):
        raise ValueError(f"incomplete startup, hot loop or trap trace: {reached}")
    return top - lowest


def measure(out, runner, upstream, config, corrupt=False):
    out.mkdir()
    flags = ["-march=rv32imfc_zicsr", "-mabi=ilp32f", "-Os", "-msave-restore",
             "-ffreestanding", "-fno-builtin", "-ffunction-sections", "-fdata-sections",
             "-fstack-usage", "-msmall-data-limit=0", "-ffp-contract=off", "-DNUM_FLOAT",
             "-Wall", "-Wextra", "-Werror", f"-DEXPECT_CONFIG_FNV={config['fnv1a']}u",
             *["-I" + str(p) for p in (SOURCE / "compat", upstream, HISTORICAL / "src", out)]]
    sources = [SOURCE / "start.S", FIRMWARE / "startup-copy.S", SOURCE / "runtime.c",
               SOURCE / "main.c", upstream / "bmi2.c", upstream / "bmi270.c",
               HISTORICAL / "src/control_step.c", HISTORICAL / "src/control_init.c"]
    runner.command([sys.executable, HISTORICAL / "scenario/gen_params.py", out / "params_gen.inc"],
                   out, "params")
    objects = []
    for src in sources:
        obj = out / (src.stem + ".o")
        extra = ["-flto"] if src.parent == upstream else []
        if corrupt and src == SOURCE / "main.c":
            extra.append("-DBAD_CONFIG")
        runner.command([PREFIX+"gcc", *flags, *extra, "-c", src, "-o", obj], out, src.stem)
        objects.append(obj)
    result = {}
    for layout, origin, cold in (("mcu", 0x20000000, 0x10ff0000),
                                 ("replay", 0x80000000, 0x80ff0000)):
        elf = out / (layout + ".elf")
        relocate = ["-Wl,--defsym,f01_qemu_replay=1"] if layout == "replay" else []
        runner.command([PREFIX+"gcc", *flags, "-flto", "-nostdlib", "-Wl,--gc-sections,--wrap=main",
                        *relocate, "-T", FIRMWARE/"s3-placement.ld", f"-Wl,-Map={out}/{layout}.map",
                        *objects, "-lgcc", "-o", elf], out, "link-"+layout)
        nm = runner.command([PREFIX+"nm", "-n", elf], out, "symbols-"+layout)
        syms = {p[2]: int(p[0], 16) for line in nm.splitlines() if len(p := line.split()) == 3}
        runner.command([PREFIX+"objdump", "-d", elf], out, "disassembly-"+layout)
        blob = out / (layout+".config")
        runner.command([PREFIX+"objcopy", "-O", "binary", "-j", ".imu_config", elf, blob],
                       out, "extract-"+layout)
        used = syms["__stack_top"] - origin
        if (used != syms["__app_used"] or used + 960 > 14336 or
                syms["__stack_top"] - syms["__stack_bottom"] != 1152 or
                syms["_start"] != origin or syms["bmi270_config_file"] != cold or
                sha(blob) != config["sha256"]):
            raise ValueError(f"invalid {layout} image allocation or configuration")
        result[layout] = dict(used_bytes=used, free_bytes=14336-used, sha256=sha(elf))
        if layout == "replay":
            result["execution"] = runner.execute(out, elf, config, trace=not corrupt,
                                                 fault="BAD_CONFIG" if corrupt else None)
            if not corrupt:
                result["observed_stack_bytes"] = check_stack(out/"qemu.trace", syms)
    if result["mcu"]["used_bytes"] != result["replay"]["used_bytes"]:
        raise ValueError("replay footprint differs from MCU placement")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    out = parser.parse_args().output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True)
    runner = Runner(out)
    paths = [FIRMWARE/"s3-placement.ld", FIRMWARE/"startup-copy.S", Path(__file__), SOURCE/"start.S",
             SOURCE/"runtime.c", SOURCE/"main.c", SOURCE/"compat/stdio.h", *sorted((HISTORICAL/"src").glob("*.h")),
             HISTORICAL/"src/control_init.c", HISTORICAL/"src/control_step.c", HISTORICAL/"scenario/gen_params.py",
             ROOT/"tools/spikes/s3_memory/firmware.py", ROOT/"tools/spikes/s3_memory/bmi270.lock.json"]
    result = dict(status="failed", command=sys.argv, commands=runner.commands,
                  commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
                  source_sha256={str(p.relative_to(ROOT)): sha(p) for p in paths})
    try:
        result["compiler"] = runner.command([PREFIX+"gcc","--version"],out,"compiler").splitlines()[0]
        upstream, config = runner.upstream()
        result["cold_config"] = config
        result["fixture"] = measure(out/"fixture", runner, upstream, config)
        result["negative"] = measure(out/"bad-config", runner, upstream, config, corrupt=True)
        result["status"] = "pass"
    finally:
        (out/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(result["status"], result["fixture"], result["negative"]["execution"], flush=True)


if __name__ == "__main__":
    main()
