"""F01 diagnostic: loaded SPI request through the last SRAM write on production RTL."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path.cwd()
HERE = Path(__file__).resolve().parent
FIRMWARE = ROOT / "sw/flight/resource-proof"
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


def peer_link_command(model, source, output):
    """Link a second pin-level peer against the same compiled production model."""
    obj = model / "obj"
    root = subprocess.check_output(["verilator", "--getenv", "VERILATOR_ROOT"], text=True).strip()
    include = Path(root) / "include"
    return ["g++", "-std=c++20", "-O2", "-I"+str(obj), "-I"+str(include), "-I"+str(include/"vltstd"),
            source, obj/"VFlightIoProbe__ALL.a", obj/"verilated.o", obj/"verilated_threads.o",
            obj/"verilated_timing.o", "-pthread", "-o", output]


def model(out, unified_rom=None):
    emit = out / "emit"
    run([sys.executable, "dv/soc/prepare_production.py"], out / "prepare.log")
    rom = unified_rom or ROOT / "build/t36/rom/rom.hex"
    profile = " --unified-32" if unified_rom else ""
    run([sys.executable, "tools/sbt.py",
         f'set hw / Test / unmanagedSources += file("{HERE}/FlightIoProbe.scala")',
         f"hw/Test/runMain deadhorse.top.EmitFlightIoProbe {emit} {rom}{profile}"],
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


def application(out, profile, setup, defines=(), sensor=None, float_hot_o2=False, fixed_hot_lto=False,
                fixed_outline_once=False):
    out.mkdir()
    run([sys.executable, CONTROL / "scenario/gen_params.py", out / "params_gen.inc"], out / "params.log")
    gcc = "riscv64-unknown-elf-gcc"
    unified = "F01_UNIFIED_SRAM" in defines
    soc_map = ROOT / "build/t20/map"
    if unified:
        soc_map = out / "soc-map"
        run([sys.executable, ROOT/"hw/top/reference/check_soc_map.py",
             "--fpga-unified-sram", "--output", soc_map], out/"soc-map.log")
    includes = [out, CONTROL / "src", ROOT / "sw/hal", soc_map,
                ROOT / "build/t20/i1/spi_host", ROOT / "build/t20/i1/uart", ROOT / "build/t23/dma",
                ROOT / "build/t21/timers"]
    flags = ["-march=rv32imfc_zicsr", "-mabi=ilp32f", "-Os", "-ffreestanding", "-fno-builtin",
             "-ffunction-sections", "-fdata-sections", "-fstack-usage", "-ffp-contract=off",
             "-msmall-data-limit=0", *PROFILES[profile]]
    if setup == "per-request":
        flags.append("-DPER_REQUEST_DESCRIPTOR")
    flags.extend("-D" + define for define in defines)
    objects = []
    sources = [FIRMWARE / "io-start.S", FIRMWARE / "io-workload.c", CONTROL / "src/control_step.c",
               CONTROL / "src/control_init.c"]
    if sensor:
        upstream, config = sensor
        includes.extend([upstream, ROOT/"sw/flight/memory-measurement/compat", ROOT/"build/t30/qspi"])
        flags.extend(["-DINTEGRATED_STARTUP", f"-DEXPECT_CONFIG_FNV={config['fnv1a']}u", "-msave-restore"])
        sources.extend([FIRMWARE/"io-bmi-startup.c", upstream/"bmi2.c", upstream/"bmi270.c"])
    for src in sources:
        obj = out / (src.stem + ".o")
        extra = ["-flto"] if sensor and (src.parent == upstream or src.name == "io-bmi-startup.c") else []
        if fixed_hot_lto and src.name in ("io-workload.c", "control_step.c"):
            extra = ["-flto"]
        if fixed_outline_once and src.name == "control_step.c":
            extra = ["-fno-inline-functions-called-once"]
        if float_hot_o2 and profile == "float" and src.name == "control_step.c":
            extra = ["-O2"]
        run([gcc, *flags, *extra, *["-I" + str(p) for p in includes], "-c", src, "-o", obj],
            out / (src.stem + ".log"))
        objects.append(obj)
        if sensor and src.name == "control_init.c":
            # Cold data only. Keep every executable byte in the CRC-checked ABI3 image.
            template = out / "controller.template"
            run(["riscv64-unknown-elf-objcopy", "--dump-section", f".rodata.init_state={template}",
                 "--rename-section", ".rodata.init_state=.factory.controller", obj], out/"template.log")
            checksum = 2166136261
            for value in template.read_bytes():
                checksum = ((checksum ^ value) * 16777619) & 0xffffffff
            flags.append(f"-DEXPECT_TEMPLATE_FNV={checksum}u")
    elf = out / "app.elf"
    link_flags = ["-Wl,--defsym,f01_integrated=1"] if sensor else []
    if "F01_RUNTIME_RAM" in defines:
        link_flags.append("-Wl,--defsym,f01_runtime_ram=1,--defsym,f01_history_bytes=16384")
    linker = FIRMWARE/"bench/unified.ld" if unified else FIRMWARE/"io.ld"
    run([gcc, *flags, *link_flags, "-nostdlib", "-Wl,--gc-sections", f"-Wl,-Map={out}/app.map",
         "-T", linker, *objects, "-lgcc", "-o", elf], out / "link.log")
    run(["riscv64-unknown-elf-objdump", "-d", elf], out / "app.dis")
    run(["riscv64-unknown-elf-nm", "-n", elf], out / "symbols")
    symbols = {p[2]: int(p[0], 16) for line in (out / "symbols").read_text().splitlines()
               if len(p := line.split()) == 3}
    binary = out / "app.bin"
    run(["riscv64-unknown-elf-objcopy", "-R", ".imu_config", "-R", ".controller_template",
         "-O", "binary", elf, binary], out / "binary.log")
    perf = binary.read_bytes()
    perf += bytes(-len(perf) % 4)
    image = bundle(perf, bytes.fromhex("73005010"), start_lite=False, allocation=symbols["__app_used"],
                   main_sram_kib=32 if unified else 16)
    nor = flash({1: image}, stride=20480 if unified else 16384)
    if sensor:
        blob = out/"imu.config"
        run(["riscv64-unknown-elf-objcopy", "-j", ".imu_config", "-O", "binary", elf, blob], out/"config.log")
        data = blob.read_bytes()
        if (len(data) != 8192 or symbols["bmi270_config_file"] != 0x1000e000
                or hashlib.sha256(data).hexdigest() != config["sha256"] or nor[0xe000:] != b"\xff"*8192):
            raise ValueError("unexpected factory configuration or slot overlap")
        nor[0xe000:] = data
        template = (out / "controller.template").read_bytes()
        packed = out / "linked.template"
        run(["riscv64-unknown-elf-objcopy", "-j", ".controller_template", "-O", "binary",
             elf, packed], out/"linked-template.log")
        if (not template or template != packed.read_bytes() or len(template) > 4096
                or nor[0xd000:0xe000] != b"\xff"*4096):
            raise ValueError("unexpected controller template or slot overlap")
        nor[0xd000:0xd000+len(template)] = template
    (out / "slot-a.flash").write_bytes(nor)
    return symbols


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--descriptor", choices=("per-request", "dedicated"), default="per-request",
                        help="time all RX setup writes or reuse one immutable channel descriptor")
    parser.add_argument("--negative-controls", action="store_true")
    parser.add_argument("--control-frames", type=int, default=6,
                        help="number of complete control releases per profile (6 to 1024)")
    parser.add_argument("--rx-after-start", action="store_true",
                        help="program and arm the SPI RX channel during command transmission")
    args = parser.parse_args()
    if not 6 <= args.control_frames <= 1024:
        parser.error("--control-frames must be between 6 and 1024")
    if args.rx_after_start and args.descriptor != "per-request":
        parser.error("the RX-after-start experiment times the complete per-request descriptor")
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    sources = [*sorted(HERE.glob("io*")), *sorted(FIRMWARE.rglob("*")), HERE / "FlightIoProbe.scala",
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
        symbols = application(directory, profile, args.descriptor, (*defines, f"FRAME_COUNT={args.control_frames}"))
        log = directory / "simulation.log"
        reads = args.control_frames * (2 if profile == "float" else 1)
        try:
            run([out / "obj/VFlightIoProbe", directory / "slot-a.flash",
                 *[format(symbols[name], "x") for name in SYMBOLS], str(reads), str(args.control_frames)], log)
        except subprocess.CalledProcessError as error:
            entry = {"returncode": error.returncode, "failure": log.read_text().splitlines()[-1]}
        else:
            entry = json.loads(log.read_text().splitlines()[-1])
            entry["sampled_spi_deadline_met"] = max(entry["spi_cycles"]) < 1200
        entry["allocated_bytes_including_stack"] = symbols["__app_used"]
        result[profile] = entry
        (out / "io-results.json").write_text(json.dumps(result, indent=2) + "\n")
        print(profile, entry, flush=True)
    if args.negative_controls:
        faults = {"STARVE_RECORDER": "missing concurrent UART RX/TX during burst",
                  "DELAY_TIMER_IRQ": "core trap/fixture fault at",
                  "EXCEED_STACK": "reserved stack exceeded",
                  "STARVE_RADIO": "UART RX unread ring reached capacity"}
        detected = {}
        for fault, expected in faults.items():
            directory = out / fault.lower()
            frames = 12 if fault == "STARVE_RADIO" else 6
            symbols = application(directory, "fixed", args.descriptor, (*defines, fault, f"FRAME_COUNT={frames}"))
            if fault == "DELAY_TIMER_IRQ":
                expected += " " + str(symbols["f01_fault"])
            proc = subprocess.run([out / "obj/VFlightIoProbe", directory / "slot-a.flash",
                                   *[format(symbols[name], "x") for name in SYMBOLS], str(frames), str(frames)],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            (directory / "simulation.log").write_text(proc.stdout)
            if proc.returncode != 1 or not proc.stdout.rstrip().endswith(expected):
                raise RuntimeError(f"{fault}: expected '{expected}', got {proc.stdout[-200:]}")
            detected[fault] = expected
            (out / "negative-controls.json").write_text(json.dumps(detected, indent=2) + "\n")
    return 0 if all("failure" not in p and p["sampled_spi_deadline_met"] and not p["control_deadline_misses"]
                    for p in result.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
