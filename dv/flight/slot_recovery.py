"""Boot three integrated F01 profiles from one NOR and progressively corrupt the field slots."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

from integrated_measure import sha
from io_measure import HERE, ROOT, SYMBOLS, bundle, flash, peer_link_command, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--integrated", type=Path, required=True, help="completed --fixed-fallback --slow-reserve run")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    model, apps, out = (path.resolve() for path in (args.model, args.integrated, args.output))
    for path in (model, apps, out):
        path.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    baseline = json.loads((apps/"result.json").read_text())
    archive = model/"obj/VFlightIoProbe__ALL.a"
    if not baseline["source_unchanged"] or sha(archive) != baseline["production_model_sha256"]:
        raise ValueError("integrated build or production model identity mismatch")
    peer = out/"peer"
    run(peer_link_command(model, HERE/"io-peer.cpp", peer), out/"link.log")
    # Slot 0 is golden, 1 is A, 2 is B. All three must share the factory data.
    profiles = ("fixed500", "fixed", "hybrid")
    slots, symbols = {}, {}
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument("--frames", type=int, default=128)
    count = options.parse_known_args(baseline["command"][1:])[0].frames
    if not 6 <= count <= 1024 or "--slow-reserve" not in baseline["command"]:
        raise ValueError("expected an integrated run with slow work and a known release count")
    newer_a = None
    factory = None
    for slot, profile in enumerate(profiles):
        folder = apps/profile
        evidence = baseline["profiles"][profile]
        image = folder/"slot-a.flash"
        if (not evidence["pass"] or sha(image) != evidence["flash_sha256"]
                or sha(folder/"app.elf") != evidence["elf_sha256"]
                or sha(folder/"imu.config") != baseline["sensor"]["sha256"]):
            raise ValueError(f"{profile} input identity or baseline failure")
        nor = image.read_bytes()
        if factory is None:
            factory = nor[0xd000:]
        if factory != nor[0xd000:]:
            raise ValueError("profiles require incompatible factory data")
        perf = (folder/"app.bin").read_bytes()
        perf += bytes(-len(perf) % 4)
        # Reconstruct the original slot with the normal ABI writer, checking
        # payload, padding and header before changing only its generation.
        lite = bytes.fromhex("73005010")
        fields = dict(start_lite=False, allocation=evidence["allocated_bytes"])
        original = bundle(perf, lite, **fields)
        if nor[0x5000:0x5000+len(original)] != original:
            raise ValueError(f"{profile} packaged payload differs from ELF build")
        slots[slot] = bundle(perf, lite, generation=slot, **fields)
        if slot == 1:
            newer_a = bundle(perf, lite, generation=3, **fields)
        nm = subprocess.check_output(["riscv64-unknown-elf-nm", "-n", folder/"app.elf"], text=True)
        symbols[profile] = {w[2]: w[0] for line in nm.splitlines() if len(w := line.split())==3}

    image = flash(slots)
    image[0xd000:] = factory
    bad_observer = out/"wrong-expectation.bin"
    wrong = bytearray((apps/"hybrid/app.bin").read_bytes())
    wrong[0] ^= 1
    bad_observer.write_bytes(wrong)

    def exercise(case):
        name, slot, damaged, wrong_observer = case
        profile = profiles[slot]
        folder = apps/profile
        boot = bytearray(image)
        if name == "newest-a":
            boot[0x5000:0x5000+len(newer_a)] = newer_a
        for bad in damaged:
            boot[4096 + 16384*bad + 256] ^= 1  # Leave both stored CRCs unchanged.
        rom = out/(name+".flash")
        rom.write_bytes(boot)
        reads = count*(2 if profile=="fixed500" else 1)
        syms = symbols[profile]
        command = [peer, rom, *[syms[s] for s in SYMBOLS], str(reads), str(count),
                   "--sensor", folder/"imu.config", syms["f01_slow_begin"], syms["f01_slow_end"],
                   "--expect-app", bad_observer if wrong_observer else folder/"app.bin"]
        log = out/(name+".log")
        with log.open("w") as stream:
            rc = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT).returncode
        last = log.read_text().splitlines()[-1]
        result = dict(flash_sha256=sha(rom), expected_profile=profile, log=log.name, returncode=rc)
        if wrong_observer:
            result.update(passed=rc==1 and last=="retired instruction differs from expected binary at 536870912",
                          observed=last)
        elif rc:
            result.update(passed=False, observed=last)
        else:
            t = json.loads(last)
            result.update(releases=len(t["control_complete_cycles"]), misses=t["control_deadline_misses"],
                          spi_reads=len(t["spi_cycles"]), max_spi_cycles=max(t["spi_cycles"]),
                          matched_instructions=t["matched_application_instructions"])
            result["passed"] = (result["releases"]==count and result["spi_reads"]==reads and
                                result["misses"]==0 and result["max_spi_cycles"]<1200 and
                                result["matched_instructions"]>t["armed_instructions_checked"]>0)
        return name, result

    cases = [("newest-b", 2, (), False), ("newest-a", 1, (), False), ("bad-b-use-a", 1, (2,), False),
             ("bad-a-b-use-golden", 0, (2,1), False), ("wrong-expectation", 2, (), True)]
    with ThreadPoolExecutor(max_workers=len(cases)) as pool:
        results = dict(pool.map(exercise, cases))
    receipt = dict(commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                   command=sys.argv, integrated_receipt_sha256=sha(apps/"result.json"),
                   model_sha256=sha(archive), peer_sha256=sha(peer), runner_sha256=sha(Path(__file__)),
                   peer_source_sha256=sha(HERE/"io-peer.cpp"), cases=results,
                   passed=all(r["passed"] for r in results.values()))
    (out/"result.json").write_text(json.dumps(receipt, indent=2)+"\n")
    print(json.dumps(results, indent=2))
    return int(not receipt["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
