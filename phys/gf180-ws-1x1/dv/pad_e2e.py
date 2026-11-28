"""Boot the GPIO echo / USB attach firmware via a real ROM-readable flash image."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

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
    args = parser.parse_args()
    out = (ROOT / args.output).resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    soc = validate(yaml.safe_load((ROOT / "hw/top/reference/soc.yaml").read_text()))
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
    subprocess.run([sys.executable, HERE / "pad_boot.py", "--chip", args.chip,
                    "--application-flash", image.relative_to(ROOT),
                    "--output", (out / "simulation").relative_to(ROOT)], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
