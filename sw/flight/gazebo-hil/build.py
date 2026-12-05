"""Build and package the stepped Gazebo hover image in a fresh build directory."""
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--realtime", action="store_true", help="500 Hz external receiver bench image")
    assisted=parser.add_mutually_exclusive_group()
    assisted.add_argument("--altitude-hold",action="store_true",help="500 Hz bench with pilot-selected barometric height hold")
    assisted.add_argument("--position-hold",action="store_true",help="500 Hz bench with assisted ground takeoff, velocity and position hold")
    assisted.add_argument("--vtol",action="store_true",help="position-assisted Gazebo bench with reversible fixed-wing flight")
    assisted.add_argument("--unalaska",action="store_true",help="Unalaska 750 mm tilt-tail tricopter flying-wing VTOL profile")
    parser.add_argument("--native",action="store_true",help="also build the interactive 500 Hz host reference")
    args = parser.parse_args()
    if args.unalaska:
        args.vtol = True
    if args.vtol:
        args.position_hold = True
    if args.altitude_hold or args.position_hold:
        args.realtime = True
    if args.native and not args.realtime:
        parser.error("--native requires --realtime or --altitude-hold")
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    app = out / "board-app"
    app.mkdir()
    control = ROOT / "sw/flight/loop-measurement"
    linker = ROOT / "sw/flight/resource-proof/io.ld"
    sources = [HERE / "start.S", HERE / "hil.c", control / "src/control_step.c",
               control / "src/control_init.c"]
    inputs = [*sources, linker, HERE / "build.py", control / "scenario/gen_params.py",
              control / "src/control.h", control / "src/num_fixed.h"]
    gcc = "riscv64-unknown-elf-gcc"
    flags = ["-march=rv32imfc_zicsr", "-mabi=ilp32f", "-Os", "-ffreestanding",
             "-fno-builtin", "-msmall-data-limit=0", "-ffunction-sections",
             "-fdata-sections", "-fstack-usage", "-Wall", "-Wextra", "-Werror"]
    includes = [app, control / "src", app / "soc-map"]
    if args.realtime:
        flags.append("-DGAZEBO_REALTIME")
        includes.append(ROOT / "sw/hal")
        inputs += [HERE / "realtime.h", ROOT / "sw/hal/dma_ring.h"]
    if args.altitude_hold or args.position_hold:
        flags.append("-DGAZEBO_ALTITUDE")
        inputs.append(HERE / "altitude.h")
    if args.position_hold:
        flags.append("-DGAZEBO_POSITION")
        inputs.append(HERE / "position.h")
    if args.native:
        inputs.append(HERE / "native_rt_io.h")
    if args.vtol:
        flags.extend(["-DGAZEBO_VTOL", "-fno-math-errno"])
        inputs.append(HERE / "unalaska.h")
        sources[2]=HERE / "vtol_control_step.c"
        inputs.append(sources[2])
    with (out / "build.log").open("w") as log:
        def run(command):
            subprocess.run(command, cwd=ROOT, check=True, stdout=log, stderr=subprocess.STDOUT)

        run([sys.executable, "hw/top/reference/check_soc_map.py", "--fpga-unified-sram",
             "--output", app / "soc-map"])
        peripherals = ["spi_host", "dma", "timers", "pinmux"]
        if args.realtime:
            peripherals.append("uart")
        for name in peripherals:
            description = ROOT / f"hw/ip/{name}/{name}.regmap.yaml"
            includes.append(app / name)
            inputs.append(description)
            run([sys.executable, "hw/regmap/regmap.py", description, "--out", app / name])
        run([sys.executable, control / "scenario/gen_params.py", app / "params_gen.inc",
             *(["500"] if args.realtime else [])])
        if args.realtime:
            crc = []
            for x in range(256):
                for _ in range(8):
                    x = ((x << 1) ^ (0xd5 if x & 0x80 else 0)) & 255
                crc.append(str(x))
            (app/"crsf_crc.inc").write_text(",".join(crc)+"\n")
        objects = []
        for src in sources:
            obj = app / (src.stem + ".o")
            run([gcc, *flags, *["-I" + str(d) for d in includes], "-c", src, "-o", obj])
            objects.append(obj)
        elf = app / "app.elf"
        run([gcc, *flags, "-nostdlib", "-Wl,--gc-sections,--defsym,f01_unified_ram=1",
             f"-Wl,-Map={app}/app.map", "-T", linker, *objects, "-lgcc", "-o", elf])
        run(["riscv64-unknown-elf-objcopy", "-O", "binary", elf, app / "app.bin"])
        if args.native:
            native=["gcc","-Os","-Wall","-Wextra","-Werror","-DGAZEBO_NATIVE_RT","-DGAZEBO_REALTIME",
                    *[d for d in flags if d in ("-DGAZEBO_ALTITUDE","-DGAZEBO_POSITION","-DGAZEBO_VTOL","-fno-math-errno")],
                    *["-I"+str(d) for d in includes],*sources[1:]]
            run([*native,"-o",out/"rt-sil"])
            if args.vtol:
                run([*native,"-DGAZEBO_CRSF_BYTEWISE_TEST","-o",out/"rt-bytewise"])
    syms = subprocess.check_output(["riscv64-unknown-elf-nm", "-n", elf], text=True)
    (app / "symbols").write_text(syms)
    symbols = {p[2]: int(p[0], 16) for line in syms.splitlines() if len(p := line.split()) == 3}
    payload = (app / "app.bin").read_bytes()
    allocation = symbols["__app_used"]
    image = bundle(payload + bytes(-len(payload) % 4), bytes.fromhex("73005010"),
                   start_lite=False, allocation=allocation, main_sram_kib=32)
    flash_path = app / "slot-a.flash"  # Historical artifact name consumed by the fixture.
    layout = "slot-a"
    if len(image)<=20480:
        nor = flash({1: image}, stride=20480)
        flash_path.write_bytes(nor)
    else:
        # Use the existing ABI3 factory layout for a larger standalone app.
        # The attached NOR models 64 KiB followed by erased flash.
        layout = "golden"
        packager = ROOT / "sw/host/package_app.py"
        inputs += [packager, ROOT / "dv/soc/boot/image.py"]
        subprocess.run([sys.executable,packager,"--bin",app/"app.bin","--output",flash_path,
                        "--layout",layout,"--allocation",str(allocation),"--require-f"],check=True)
        nor = flash_path.read_bytes()
    (out / "bench-nor.hex").write_text("".join(nor[i:i+4].hex() + "\n" for i in range(0, len(nor), 4)))
    profile = "gazebo-realtime-crsf500" if args.realtime else "gazebo-hover-stepped"
    if args.altitude_hold:
        profile = "gazebo-realtime-altitude500"
    if args.position_hold:
        profile = "gazebo-realtime-position500"
    if args.vtol:
        profile = "gazebo-realtime-vtol500"
    metadata = dict(profile=profile, airframe="unalaska",
                    flash_layout=layout, sram_layout="unified", main_sram_bytes=32768,
                    application_bytes=30720, payload_bytes=len(payload), allocation=allocation,
                    sha256=hashlib.sha256(nor).hexdigest(),
                    compiler=subprocess.check_output([gcc, "-dumpfullversion"], text=True).strip(),
                    sources={p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in inputs})
    if args.native:
        metadata["native_sha256"]=hashlib.sha256((out/"rt-sil").read_bytes()).hexdigest()
    (app / "expected.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(f"Gazebo hover firmware: {len(payload)} payload bytes, {allocation} allocated, {metadata['sha256']}")


if __name__ == "__main__":
    main()
