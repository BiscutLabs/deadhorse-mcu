"""Build standalone timer-marker apps, optionally exercising every application SRAM word."""
import argparse
from pathlib import Path
import struct
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--full-window",action="store_true",
                   help="build two 30 KiB images whose output depends on the last word of SRAM")
    args = p.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT/"build")
    out.mkdir(parents=True,exist_ok=False)
    subprocess.run([sys.executable,ROOT/"hw/top/reference/check_soc_map.py","--fpga-unified-sram",
                    "--output",out/"map"],check=True,cwd=ROOT)
    for unit in ("timers","pinmux"):
        subprocess.run([sys.executable,ROOT/"hw/regmap/regmap.py",
                        ROOT/f"hw/ip/{unit}/{unit}.regmap.yaml","--out",out/unit],check=True,cwd=ROOT)
    cases = (("full",1160),("full-alt",1240)) if args.full_window else (("A",1000),("B",1080))
    for name, base in cases:
        folder = out/name
        folder.mkdir()
        elf = folder/"marker.elf"
        binary = folder/"marker.bin"
        options = (["-DMARKER_FROM_TAIL","-Wl,--defsym,last_marker=0x200077fc","-fstack-usage"]
                   if args.full_window else [f"-DMARKER_BASE_US={base}"])
        subprocess.run(["riscv64-unknown-elf-gcc","-march=rv32imc_zicsr","-mabi=ilp32","-Os",
                        "-msmall-data-limit=0","-ffreestanding","-nostdlib","-Wall","-Wextra","-Werror",
                        "-Wl,-Ttext=0x20000000,-e,_start,--no-relax","-Wl,--build-id=none",
                        *["-I"+str(out/k) for k in ("map","timers","pinmux")],*options,
                        HERE/"start.S",HERE/"marker.c","-o",elf],check=True)
        # The default linker script places .text and .text.start according to section order.
        main_entry = next(int(row.split()[0],16) for row in subprocess.check_output(
            ["riscv64-unknown-elf-nm",str(elf)],text=True).splitlines() if row.endswith(" _start"))
        subprocess.run(["riscv64-unknown-elf-objcopy","-O","binary",elf,binary],check=True)
        if args.full_window:
            program = binary.read_bytes()
            if len(program)>30716:
                raise ValueError("test application code overlaps its final marker word")
            stack = [line.split("\t")[1:] for p in folder.glob("*.su")
                     for line in p.read_text().splitlines() if line.split("\t")[0].endswith(":marker")]
            if stack!=[["0","static"]]:
                raise ValueError(f"full-window marker must use zero stack bytes, found {stack}")
            # These are initialized application bytes, covered by the ROM's performance payload CRC.
            fill = bytes((i*73+(i>>8))%256 for i in range(len(program),30716))
            binary.write_bytes(program+fill+struct.pack("<I",base))
        subprocess.run([sys.executable,ROOT/"sw/host/package_app.py","--bin",binary,"--entry-offset",
                        hex(main_entry-0x20000000),"--output",folder/"marker.flash"],check=True)


if __name__=="__main__":
    main()
