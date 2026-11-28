"""Boot the GPIO echo / USB attach firmware via a real ROM-readable flash image."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from verify_pad_observations import DEVICE, GPIO_LEVELS, verify

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "dv/soc/boot"))
from image import bundle, flash
sys.path.insert(0, str(ROOT / "hw/top/reference"))
from check_soc_map import validate
import yaml


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chip", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--primary-only", action="store_true",
                        help="Run the T46 baseline without the additional T45 backup replay")
    args = parser.parse_args()
    out = (ROOT / args.output).resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    soc_path = ROOT / "hw/top/reference/soc.yaml"
    soc = validate(yaml.safe_load(soc_path.read_text()))
    pad_map = HERE.parent / "pad-map.yaml"
    plan = yaml.safe_load(pad_map.read_text())
    # These indices belong to the independent board fixture. Reject stale wiring.
    pads = {}
    for group, name, lane, expected in (
        ("inputs", "uart_rx", 0, 6), ("bidir", "uart_tx", 0, 9),
        ("bidir", "gpio", 0, 1), ("bidir", "gpio", 1, 2), ("bidir", "gpio", 2, 3),
        ("inputs", "usb_vbus", 0, 11), ("bidir", "usb_data", 0, 34),
        ("bidir", "usb_data", 1, 35), ("bidir", "usb_pullup", 0, 36),
    ):
        indices = [i for i, _, function, n in plan[group] if (function, n) == (name, lane)]
        if indices != [expected]:
            raise ValueError(f"Package test expects {name}[{lane}] at {group}[{expected}], found {indices}")
        pads[f"{name}[{lane}]"] = f"{'input' if group == 'inputs' else 'bidir'}_PAD[{expected}]"
    if plan["aliases"]["boot_mode"] != "gpio1":
        raise ValueError("Package boot strap differs from GPIO1")
    addresses = {r["name"]: r["base"] for r in soc["regions"]}
    ram = addresses["performance_sram"]
    source = HERE / "pad_e2e.S"
    elf = out / "application.elf"
    binary = out / "application.bin"
    cmd = ["riscv64-unknown-elf-gcc", "-march=rv32imc_zicsr", "-mabi=ilp32",
           "-nostdlib", "-Wl,--no-relax,-e,_start", f"-Wl,-Ttext={hex(ram)}",
           f"-DGPIO_BASE={addresses['gpio_pinmux']}", f"-DUSB_BASE={addresses['usb']}",
           str(source), "-o", str(elf)]
    subprocess.run(cmd, check=True)
    subprocess.run(["riscv64-unknown-elf-objcopy", "-O", "binary", elf, binary], check=True)
    code = binary.read_bytes()
    # A paired bundle includes a valid lite image even when its start flag is clear.
    lite_park = bytes.fromhex("6f000000")
    image = out / "flash.bin"
    image.write_bytes(flash({1: bundle(code + bytes(-len(code) % 4), lite_park,
                                       start_lite=False)}))
    (out / "image.json").write_text(json.dumps({
        "compile": cmd, "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                  for p in (source, elf, binary, image)}
    }, indent=2) + "\n")
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    receipt = dict(status="running", revision=subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        scope="Digital package-pad simulation with production ROM and modeled board, SRAM and analog macros",
        pad_assignment=pads, boot_mode="gpio1", gpio_stimulus=GPIO_LEVELS,
        expected_descriptor=DEVICE.hex(),
        clock_sources=["OSC_IN"] if args.primary_only else ["OSC_IN", "EXT_CLK_IN"],
        input_sha256={str(p.relative_to(ROOT)):sha(p) for p in (
            Path(__file__).resolve(), HERE/"verify_pad_observations.py", soc_path, pad_map, ROOT/"dv/soc/boot/image.py",
            ROOT/"hw/top/reference/check_soc_map.py", out/"image.json")},
        checks={})
    checks = [
        ("map", [HERE.parent/"check_pad_map.py", "--template", args.chip]),
        ("boundary", [HERE/"pad_boundary.py"]),
        ("simulation", [HERE/"pad_boot.py", "--chip", args.chip, "--package-suite",
                        "--application-flash", image.relative_to(ROOT),
                        *(["--primary-only"] if args.primary_only else [])]),
    ]
    try:
        for name, args_for_check in checks:
            command = [sys.executable, *map(str, args_for_check), "--output", str((out/name).relative_to(ROOT))]
            began = time.monotonic()
            result = subprocess.run(command, cwd=ROOT)
            record = dict(command=command, seconds=time.monotonic()-began, returncode=result.returncode)
            receipt["checks"][name] = record
            result.check_returncode()
            record["receipt_sha256"] = sha(out/name/"result.json")
        verify(out/"simulation", args.primary_only)
        receipt["status"] = "pass"
    except Exception as error:
        receipt.update(status="failed", error=str(error))
        raise
    finally:
        receipt["seconds"] = time.monotonic() - start
        (out/"result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print("PASS package UART recovery, GPIO reset/restart, USB descriptor and both injected faults")


if __name__ == "__main__":
    main()
