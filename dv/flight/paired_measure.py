"""Cold-boot loaded F01 profiles with the measured reference lite watcher."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess

from io_measure import HERE, ROOT, SYMBOLS, bundle, flash, peer_link_command, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="completed io_measure.py directory")
    parser.add_argument("--watcher", type=Path, required=True, help="completed watcher/measure.py directory")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    model, watcher, out = (p.resolve() for p in (args.model, args.watcher, args.output))
    for p in (model, watcher, out):
        p.relative_to(ROOT/"build")
    out.mkdir(parents=True, exist_ok=False)
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    lite = (watcher/"watcher.bin").read_bytes()
    measured = json.loads((watcher/"measurement.json").read_bytes())
    sections = measured["sections"]
    data = sum(sections.get(s, 0) for s in (".bss", ".data"))
    stack = 256  # flight plan reservation, in addition to writable state
    if (measured["status"] != "pass" or measured["artifacts"]["watcher.bin"] != sha(watcher/"watcher.bin")
            or len(lite) != sections[".text"] + sections.get(".rodata", 0)
            or len(lite) > 768 or data > 384 or measured["stack_reserved"] > stack or data + stack > 1024):
        raise ValueError("reference watcher exceeds program, data or stack allocation")
    original = json.loads((model/"io-results.json").read_bytes())
    obj = model/"obj"
    run(peer_link_command(model, HERE/"io-peer.cpp", out/"peer"), out/"build-peer.log")
    symbols, payload = {}, {}
    for profile in ("fixed", "float", "hybrid"):
        app = model/profile
        symbols[profile] = {p[2]: int(p[0], 16) for line in (app/"symbols").read_text().splitlines()
                            if len(p := line.split()) == 3}
        main_bytes = (app/"app.bin").read_bytes()
        payload[profile] = main_bytes + bytes(-len(main_bytes) % 4)

    def candidate(profile, generation=1, release=True):
        return bundle(payload[profile], lite, generation=generation, start_lite=release,
                      allocation=symbols[profile]["__app_used"], lite_data=data, lite_stack=stack)

    def exercise(case):
        name, profile, slot = case
        folder = out/name
        folder.mkdir()
        generation = 0 if slot == 0 else 1
        slots = {slot: candidate(profile, generation=generation, release=name != "lite-held")}
        if name in ("newer-b", "corrupt-lite-fallback"):
            newer = bytearray(candidate("float", generation=2))
            if name == "corrupt-lite-fallback":
                newer[256+len(payload["float"])] ^= 1
            slots = {0: candidate("fixed", generation=0), 2: newer}
        rom = folder/"boot.flash"
        rom.write_bytes(flash(slots))
        frames = len(original[profile]["control_cycles"])
        reads = frames*(2 if profile == "float" else 1)
        command = [str(out/"peer"), str(rom), *[format(symbols[profile][n], "x") for n in SYMBOLS],
                   str(reads), str(frames), str(slot)]
        with (folder/"run.log").open("w") as log:
            rc = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT).returncode
        last = (folder/"run.log").read_text().splitlines()[-1]
        common = dict(command=command, returncode=rc, image_sha256=sha(rom))
        if name == "lite-held":
            if rc != 1 or last != "watcher radio power pin inactive":
                raise ValueError(f"{name} did not isolate the release failure: {last}")
            return name, dict(common, detected=last)
        if rc:
            raise ValueError(f"{name}: {last}")
        result = json.loads(last)
        if (result["control_deadline_misses"] or max(result["spi_cycles"]) >= 1200
                or len(result["spi_cycles"]) != reads or len(result["irq_entry_cycles"]) != reads*2):
            raise ValueError(f"{name} failed its loaded deadlines or sample count")
        return name, dict(common, slot=slot, profile=profile, reads=reads,
                          maximum_transfer_cycles=max(result["spi_cycles"]), irq_entries=reads*2)

    cases = [("slot-a", "fixed", 1), ("slot-b", "float", 2), ("golden", "hybrid", 0),
             ("newer-b", "float", 2), ("corrupt-lite-fallback", "fixed", 0), ("lite-held", "fixed", 1)]
    result = dict(status="running", code_bytes=len(lite), data_bytes=data, stack_allocation=stack,
                  measured_stack_bytes=measured["stack_reserved"], cases={},
                  commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                  source_sha256={str(p.relative_to(ROOT)): sha(p) for p in (
                      HERE/"io-peer.cpp", HERE/"io_measure.py", HERE/"paired_measure.py", ROOT/"dv/soc/boot/image.py",
                      model/"inputs.json", obj/"VFlightIoProbe__ALL.a", watcher/"measurement.json")})
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            for name, evidence in pool.map(exercise, cases):
                result["cases"][name] = evidence
                print(name, evidence.get("maximum_transfer_cycles", evidence.get("detected")), flush=True)
        result["status"] = "pass"
    except Exception as error:
        result.update(status="failed", error=str(error))
        raise
    finally:
        (out/"result.json").write_text(json.dumps(result, indent=2)+"\n")


if __name__ == "__main__":
    main()
