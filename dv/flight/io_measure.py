"""F01 diagnostic: loaded SPI request through the last SRAM write on production RTL."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path.cwd()
HERE = Path(__file__).resolve().parent
BOOT = ROOT / "dv/soc/boot"
sys.path.insert(0, str(BOOT))
from image import bundle, flash

CONTROL = ROOT / "sw/flight/loop-measurement"
SYMBOLS = ("f01_ready", "f01_request", "f01_control", "f01_control_end", "f01_done",
           "f01_fault", "imu_bytes", "radio_bytes", "gps_bytes", "__stack_top", "f01_readback", "timer_irq",
           "f01_frame_done")
PROFILES = {"fixed": [], "float": ["-DNUM_FLOAT"], "hybrid": ["-DHYBRID"]}


def run(args, log):
    print(log.name, flush=True)
    with log.open("w") as output:
        result = subprocess.run(args, stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        print(log.read_text()[-4000:], file=sys.stderr)
        result.check_returncode()


def model(out):
    emit = out / "emit"
    run([sys.executable, "dv/soc/prepare_production.py"], out / "prepare.log")
    run([sys.executable, "tools/sbt.py",
         f'set hw / Test / unmanagedSources += file("{HERE}/FlightIoProbe.scala")',
         f"hw/Test/runMain deadhorse.top.EmitFlightIoProbe {emit} {ROOT}/build/t36/rom/rom.hex"],
        out / "emit.log")
    sources = sorted(emit.glob("*.sv")) + sorted(emit.glob("*.v"))
    package = emit / "dm_pkg.sv"
    sources.remove(package)
    gate = ROOT / "hw/vendor/ibex_ref/vendor/lowrisc_ip/ip/prim_generic/rtl/prim_generic_clock_gating.sv"
    assert hashlib.sha256((emit / "dm_csrs.sv").read_bytes()).hexdigest() == (
        "1614f20608419d944fee249dd706e4f275dabc6cdbc9102159806ef73d05d641")
    config = out / "debug-selector.vlt"
    config.write_text('`verilator_config\n' + f'lint_off -rule CMPCONST -file "{emit}/dm_csrs.sv" '
                      '-match "Comparison is constant due to limited range*"\n')
    run(["verilator", "--cc", "--exe", "--build", "--assert", "-DENABLE_INITIAL_MEM_",
         "-DENABLE_INITIAL_REG_", "-j", "6", "--top-module", "FlightIoProbe",
         "--Mdir", out / "obj", config, package, *sources, gate, HERE / "io-peer.cpp"], out / "model.log")


def application(out, profile, setup, defines=()):
    out.mkdir()
    run([sys.executable, CONTROL / "scenario/gen_params.py", out / "params_gen.inc"], out / "params.log")
    gcc = "riscv64-unknown-elf-gcc"
    includes = [out, CONTROL / "src", ROOT / "sw/hal", ROOT / "build/t20/map",
                ROOT / "build/t20/i1/spi_host", ROOT / "build/t20/i1/uart", ROOT / "build/t23/dma",
                ROOT / "build/t21/timers"]
    flags = ["-march=rv32imfc_zicsr", "-mabi=ilp32f", "-Os", "-ffreestanding", "-fno-builtin",
             "-ffunction-sections", "-fdata-sections", "-fstack-usage", "-ffp-contract=off",
             "-msmall-data-limit=0", *PROFILES[profile]]
    if setup == "per-request":
        flags.append("-DPER_REQUEST_DESCRIPTOR")
    flags.extend("-D" + define for define in defines)
    objects = []
    for src in [HERE / "io-start.S", HERE / "io-workload.c", CONTROL / "src/control_step.c",
                CONTROL / "src/control_init.c"]:
        obj = out / (src.stem + ".o")
        run([gcc, *flags, *["-I" + str(p) for p in includes], "-c", src, "-o", obj],
            out / (src.stem + ".log"))
        objects.append(obj)
    elf = out / "app.elf"
    run([gcc, *flags, "-nostdlib", "-Wl,--gc-sections", f"-Wl,-Map={out}/app.map",
         "-T", HERE / "io.ld", *objects, "-lgcc", "-o", elf], out / "link.log")
    run(["riscv64-unknown-elf-objdump", "-d", elf], out / "app.dis")
    run(["riscv64-unknown-elf-nm", "-n", elf], out / "symbols")
    symbols = {p[2]: int(p[0], 16) for line in (out / "symbols").read_text().splitlines()
               if len(p := line.split()) == 3}
    binary = out / "app.bin"
    run(["riscv64-unknown-elf-objcopy", "-O", "binary", elf, binary], out / "binary.log")
    perf = binary.read_bytes()
    perf += bytes(-len(perf) % 4)
    image = bundle(perf, bytes.fromhex("73005010"), start_lite=False, allocation=symbols["__app_used"])
    (out / "slot-a.flash").write_bytes(flash({1: image}))
    return symbols


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--descriptor", choices=("per-request", "dedicated"), default="per-request",
                        help="time all RX setup writes or reuse one immutable channel descriptor")
    parser.add_argument("--negative-controls", action="store_true")
    parser.add_argument("--rx-after-start", action="store_true",
                        help="program and arm the SPI RX channel during command transmission")
    args = parser.parse_args()
    if args.rx_after_start and args.descriptor != "per-request":
        parser.error("the RX-after-start experiment times the complete per-request descriptor")
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    sources = [*sorted(HERE.glob("io*")), HERE / "FlightIoProbe.scala",
               *sorted((CONTROL / "src").glob("*.h")), CONTROL / "src/control_step.c",
               CONTROL / "src/control_init.c", CONTROL / "scenario/gen_params.py", BOOT / "nor.hpp",
               BOOT / "image.py", ROOT / "sw/hal/dma_ring.h"]
    provenance = dict(commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                      source_sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                                     for p in sources if p.is_file()},
                      command=sys.argv, scope="short production RTL diagnostic")
    (out / "inputs.json").write_text(json.dumps(provenance, indent=2) + "\n")
    model(out)
    result = {}
    defines = ("ARM_AFTER_START",) if args.rx_after_start else ()
    for profile in PROFILES:
        directory = out / profile
        symbols = application(directory, profile, args.descriptor, defines)
        log = directory / "simulation.log"
        run([out / "obj/VFlightIoProbe", directory / "slot-a.flash",
             *[format(symbols[name], "x") for name in SYMBOLS], "12" if profile == "float" else "6"], log)
        entry = json.loads(log.read_text().splitlines()[-1])
        entry["allocated_bytes_including_stack"] = symbols["__app_used"]
        entry["sampled_spi_deadline_met"] = max(entry["spi_cycles"]) < 1200
        result[profile] = entry
        (out / "io-results.json").write_text(json.dumps(result, indent=2) + "\n")
        print(profile, entry, flush=True)
    if args.negative_controls:
        faults = {"STARVE_RECORDER": "missing concurrent UART RX/TX during burst",
                  "DELAY_TIMER_IRQ": "core trap/fixture fault at",
                  "EXCEED_STACK": "reserved stack exceeded"}
        detected = {}
        for fault, expected in faults.items():
            directory = out / fault.lower()
            symbols = application(directory, "fixed", args.descriptor, (*defines, fault))
            if fault == "DELAY_TIMER_IRQ":
                expected += " " + str(symbols["f01_fault"])
            proc = subprocess.run([out / "obj/VFlightIoProbe", directory / "slot-a.flash",
                                   *[format(symbols[name], "x") for name in SYMBOLS], "6"],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            (directory / "simulation.log").write_text(proc.stdout)
            if proc.returncode != 1 or not proc.stdout.rstrip().endswith(expected):
                raise RuntimeError(f"{fault}: expected '{expected}', got {proc.stdout[-200:]}")
            detected[fault] = expected
            (out / "negative-controls.json").write_text(json.dumps(detected, indent=2) + "\n")
    return 0 if all(p["sampled_spi_deadline_met"] and not p["control_deadline_misses"]
                    for p in result.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
