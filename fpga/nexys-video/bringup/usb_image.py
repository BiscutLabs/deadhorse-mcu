"""Build a bootable SF3 image and a RAM-loadable ELF using the production map."""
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


def build(output, source=HERE / "usb_echo.S"):
    output = output.resolve()
    output.relative_to(ROOT / "build")
    output.mkdir(parents=True, exist_ok=True)
    soc = json.loads((ROOT / "build/t20/map/soc.json").read_bytes())
    addresses = {r["name"]: r["base"] for r in soc["regions"]}
    elf, binary = output / "usb-echo.elf", output / "usb-echo.bin"
    subprocess.run(["riscv64-unknown-elf-gcc", "-march=rv32imc_zicsr", "-mabi=ilp32",
                    "-nostdlib", "-Wl,--no-relax,-e,_start",
                    f"-Wl,-Ttext={hex(addresses['performance_sram'])}",
                    f"-DGPIO_BASE={addresses['gpio_pinmux']}", f"-DUSB_BASE={addresses['usb']}",
                    f"-DUART_BASE={addresses['uart0']}", str(source), "-o", elf], check=True)
    subprocess.run(["riscv64-unknown-elf-objcopy", "-O", "binary", elf, binary], check=True)
    app = binary.read_bytes()
    raw = flash({1: bundle(app + bytes(-len(app) % 4), bytes.fromhex("6f000000"), start_lite=False)})
    image = output / "usb-echo.flash"
    image.write_bytes(raw)
    print(image, hashlib.sha256(raw).hexdigest())
    return image


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    build(parser.parse_args().output)
