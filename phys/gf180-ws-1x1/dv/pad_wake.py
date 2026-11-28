"""Exercise retained GPIO wake using an authenticated production pad simulation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "dv/soc/boot"))
from image import bundle, flash


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pad-snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = (ROOT / args.output).resolve()
    snapshot = (ROOT / args.pad_snapshot).resolve()
    for path in (out, snapshot):
        path.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    result = {"status": "running", "commands": [], "inputs": {}, "cases": {}}

    def run(label, cmd, cwd=ROOT):
        start = time.monotonic()
        with (out / (label + ".log")).open("w") as log:
            proc = subprocess.run(list(map(str, cmd)), cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                                  timeout=600)
        result["commands"].append({"case": label, "cmd": list(map(str, cmd)),
                                   "cwd": str(cwd), "returncode": proc.returncode,
                                   "seconds": time.monotonic() - start})
        if proc.returncode:
            raise RuntimeError(f"{label} failed; see {label}.log")

    receipt_file = snapshot / "result.json"
    try:
        snapshot_receipt = json.loads(receipt_file.read_text())
        if snapshot_receipt["status"] != "pass":
            raise ValueError("Requires a passed production pad simulation")
        # Reuse the exact HDL, warning policy and tool flags from the positive
        # production model. Only its testbench C++ and build directory change.
        commands = [r["command"] for r in snapshot_receipt["commands"] if r["returncode"] == 0
                    and r["command"][0] == "verilator" and str(snapshot / "obj") in r["command"]]
        if len(commands) != 1:
            raise ValueError("Ambiguous original model build")
        cmd = commands[0].copy()
        if cmd[-1] != str(HERE / "pad_boot.cpp") or cmd[cmd.index("--top-module") + 1] != "PadBootTest":
            raise ValueError("Unexpected pad test model")
        hdl_sources = [Path(arg) for arg in cmd if Path(arg).suffix in (".sv", ".v", ".vlt")]
        if snapshot / "PadBootTest.sv" not in hdl_sources or not any(p.name == "chip_top.sv" for p in hdl_sources):
            raise ValueError("Missing package or production chip top")
        imported = snapshot_receipt["input_sha256"]
        for path in hdl_sources + [ROOT / "build/t36/rom/rom.hex", ROOT / "dv/soc/boot/nor.hpp"]:
            key = path.relative_to(ROOT).as_posix()
            if imported[key] != digest(path):
                raise ValueError(f"Stale model input {key}")
            result["inputs"][key] = imported[key]
        for key, sha in snapshot_receipt["emission_source_sha256"].items():
            if sha != digest(ROOT / key):
                raise ValueError(f"Stale emission source {key}")
        chip_receipts = [key for key in imported if Path(key).name == "chip-receipt.json"]
        if len(chip_receipts) != 1:
            raise ValueError("Ambiguous chip preparation receipt")
        chip_path = ROOT / chip_receipts[0]
        if digest(chip_path) != imported[chip_receipts[0]]:
            raise ValueError("Stale chip receipt")
        chip = json.loads(chip_path.read_text())
        for key, sha in chip["input_sha256"].items():
            if digest(ROOT / key) != sha:
                raise ValueError(f"Stale chip source {key}")
        sources = {name: ROOT / f"dv/soc/osc_sleep_{name}.S" for name in ("boot", "lite")}
        for p in [receipt_file, chip_path, HERE / "pad_wake.cpp", Path(__file__).resolve(),
                  ROOT / "dv/soc/boot/image.py", ROOT / "hw/top/reference/soc.yaml",
                  ROOT / "tools/env/lock.json", *sources.values()]:
            result["inputs"][p.relative_to(ROOT).as_posix()] = digest(p)
        soc = yaml.safe_load((ROOT / "hw/top/reference/soc.yaml").read_text())
        regions = {r["name"]: r["base"] for r in soc["regions"]}
        # Keep the original firmware's embedded helper path intact, isolated
        # under this run. Both programs run at their production RAM addresses.
        embed = out / "build/plan04/sleep-firmware"
        embed.mkdir(parents=True)
        programs = {}
        for name, arch, abi, region, flags in [
                ("lite", "rv32e_zicsr", "ilp32e", "retained_sram", []),
                ("boot", "rv32i_zicsr", "ilp32", "performance_sram", ["-DGPIO_WAKE", "-DHOST_WAKE=2"])]:
            linker = out / f"{name}.ld"
            base = regions[region]
            linker.write_text(f"ENTRY(_start)\nSECTIONS {{ . = {base}; .text : {{ *(.start) }} }}\n")
            elf = out / f"{name}.elf"
            binary = embed / "lite-helper.bin" if name == "lite" else out / "performance.bin"
            run("build-" + name, ["riscv64-unknown-elf-gcc", "-march=" + arch, "-mabi=" + abi,
                                  "-nostdlib", "-Wl,--no-relax", *flags, "-Wl,-T," + str(linker),
                                  sources[name], "-o", elf], cwd=out)
            run("symbols-" + name, ["riscv64-unknown-elf-nm", "-n", elf])
            entry = [int(line.split()[0], 16) for line in (out / f"symbols-{name}.log").read_text().splitlines()
                     if line.split()[-1:] == ["_start"]]
            if entry != [base]:
                raise ValueError(f"{name}: incorrect RAM entry")
            run("binary-" + name, ["riscv64-unknown-elf-objcopy", "-O", "binary", elf, binary])
            programs[name] = binary.read_bytes()
        image_path = out / "flash.bin"
        image_path.write_bytes(flash({1: bundle(programs["boot"], programs["lite"], start_lite=False)}))
        result["flash_sha256"] = digest(image_path)
        cmd[-1] = str(HERE / "pad_wake.cpp")
        cmd[cmd.index("--Mdir") + 1] = str(out / "obj")
        run("compile", cmd)

        def case(mode):
            label = f"retained-hf{mode}"
            run(label, [out / "obj/VPadBootTest", mode, image_path])
            result["cases"][label] = (out / (label + ".log")).read_text().strip()

        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(case, (0, 1)))
        if any(digest(ROOT / key) != sha for key, sha in result["inputs"].items()):
            raise ValueError("Input changed during pad verification")
        result["status"] = "pass"
    except Exception as error:
        result["status"] = "failed"
        result["error"] = str(error)
        raise
    finally:
        (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("PASS retained GPIO pad wake using both high-frequency clock inputs")


if __name__ == "__main__":
    main()
