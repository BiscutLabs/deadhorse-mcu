"""Boot the sensor startup and armed resource workload together on production RTL."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from io_measure import HERE, ROOT, PROFILES, SYMBOLS, application, peer_link_command, run
from startup_measure import Runner


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_manifest():
    paths = ["dv/flight", "sw/flight/resource-proof", "dv/soc/boot", "sw/flight/loop-measurement", "sw/hal",
             "sw/flight/memory-measurement/compat", "tools/spikes/s3_memory", "tools/env/lock.json"]
    git = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *paths]
    inputs = {Path(p) for p in subprocess.check_output(git, text=True).splitlines()}
    for directory in ("build/t20/map", "build/t20/i1/spi_host", "build/t20/i1/uart",
                      "build/t23/dma", "build/t21/timers", "build/t30/qspi"):
        inputs.update(Path(directory).glob("*.h"))
    return {str(p): sha(p) for p in sorted(inputs) if p.is_file()}


def check_startup_faults(out, peer, syms):
    app = out/"fixed"
    image = bytearray((app/"slot-a.flash").read_bytes())
    image[0xd000] ^= 1
    damaged = out/"bad-template.flash"
    damaged.write_bytes(image)
    controls = {}
    for name, flash, mode, status in (
            ("bad-template", damaged, "--sensor", 1),
            ("init-error", app/"slot-a.flash", "--sensor-init-error", 0)):
        cmd = [peer, flash, *[format(syms[s], "x") for s in SYMBOLS], "6", "6", mode, app/"imu.config"]
        log = out/(name+".log")
        with log.open("w") as stream:
            code = subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT).returncode
        lines = log.read_text().splitlines()
        expected = f"startup_bytes=8192 init_status={status} epochs=0"
        controls[name] = (code==1 and len(lines)>=2 and expected in lines[-2]
                          and lines[-1]==f"core trap/fixture fault at {syms['f01_fault']}")
    return controls


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="compiled FlightIoProbe directory")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--frames", type=int, default=128)
    parser.add_argument("--startup-faults", action="store_true",
                        help="also verify fail-closed startup from bad status and corrupted factory parameters")
    parser.add_argument("--slow-reserve", action="store_true",
                        help="charge plan 17 navigation, mode, telemetry and housekeeping allocations")
    parser.add_argument("--float-hot-o2", action="store_true",
                        help="compare GCC -O2 for the hard-float control routine against the default -Os")
    fixed_codegen = parser.add_mutually_exclusive_group()
    fixed_codegen.add_argument("--fixed-hot-lto", action="store_true",
                        help="measure link-time optimization across fixed control and the scheduling fixture")
    fixed_codegen.add_argument("--fixed-outline-once", action="store_true",
                        help="measure the fixed control binary with single-call inlining disabled")
    parser.add_argument("--fixed-fallback", action="store_true",
                        help="also measure fixed-point 500 Hz control with 1 kHz I/O; gains remain diagnostic")
    args = parser.parse_args()
    if not 6 <= args.frames <= 1024:
        parser.error("expected 6 through 1024 control releases")
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    sources = source_manifest()
    (out/"sources.json").write_text(json.dumps(sources, indent=2)+"\n")
    sensor = Runner(out).upstream()
    peer = out / "peer"
    run(peer_link_command(args.model.resolve(), HERE / "io-peer.cpp", peer), out / "peer.log")
    binaries = {}
    profiles = list(PROFILES)
    if args.fixed_fallback:
        profiles.append("fixed500")
    for profile in profiles:
        defines = ["ARM_AFTER_START", f"FRAME_COUNT={args.frames}"]
        if args.slow_reserve:
            defines.append("RESERVE_SLOW_WORK")
        if profile == "fixed500":
            defines.append("FIXED_FALLBACK")
        numeric = "fixed" if profile == "fixed500" else profile
        binaries[profile] = application(out/profile, numeric, "per-request", defines, sensor=sensor,
                                        float_hot_o2=args.float_hot_o2,
                                        fixed_hot_lto=args.fixed_hot_lto and numeric == "fixed",
                                        fixed_outline_once=args.fixed_outline_once and numeric == "fixed")

    def replay(profile):
        folder = out/profile
        syms = binaries[profile]
        count = args.frames * (2 if profile in ("float", "fixed500") else 1)
        cmd = [peer, folder/"slot-a.flash", *[format(syms[s], "x") for s in SYMBOLS],
               str(count), str(args.frames), "--sensor", folder/"imu.config"]
        if args.slow_reserve:
            cmd.extend(format(syms[s], "x") for s in ("f01_slow_begin","f01_slow_end"))
        log = folder/"rtl.log"
        with log.open("w") as stream:
            code = subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT).returncode
        result = dict(allocated_bytes=syms["__app_used"], elf_sha256=sha(folder/"app.elf"),
                      flash_sha256=sha(folder/"slot-a.flash"), template_sha256=sha(folder/"linked.template"),
                      returncode=code)
        if code:
            result["failure"] = log.read_text().splitlines()[-1]
        else:
            trace = json.loads(log.read_text().splitlines()[-1])
            durations = [cycle - trace["first_control_release_cycle"] - i*trace["control_period_cycles"]
                         for i, cycle in enumerate(trace["control_complete_cycles"])]
            result.update(max_release_cycles=max(durations), max_spi_cycles=max(trace["spi_cycles"]), misses=trace["control_deadline_misses"],
                          slow_job_min_cycles=trace["slow_job_min_cycles"], slow_job_max_cycles=trace["slow_job_max_cycles"],
                          observed_stack_bytes=trace["observed_stack_bytes"])
        result["pass"] = not code and not result["misses"] and result["max_spi_cycles"] < 1200
        print(profile, result, flush=True)
        return result

    with ThreadPoolExecutor(max_workers=len(PROFILES)) as pool:
        results = dict(zip(profiles, pool.map(replay, profiles)))
    controls = check_startup_faults(out, peer, binaries["fixed"]) if args.startup_faults else {}
    model = args.model.resolve()/"obj"
    receipt = dict(command=sys.argv, commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                   source_sha256=sources, source_unchanged=(sources==source_manifest()),
                   compiler=subprocess.check_output(["riscv64-unknown-elf-gcc","--version"],text=True).splitlines()[0],
                   production_model_sha256=sha(model/"VFlightIoProbe__ALL.a"), peer_sha256=sha(peer),
                   sensor=sensor[1], profiles=results, startup_faults=controls)
    (out/"result.json").write_text(json.dumps(receipt, indent=2)+"\n")
    return int(not receipt["source_unchanged"] or not all(r["pass"] for r in results.values())
               or not all(controls.values()))


if __name__ == "__main__":
    raise SystemExit(main())
