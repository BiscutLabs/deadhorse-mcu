"""Qualify the actual routed SRAM, reset controls and critical CDC inventory."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
POR = "core/soc/por/"


def rows(report):
    counts, found = {}, set()
    source = destination = None
    for line in report.read_text().splitlines():
        header = re.match(r"^(CDC-\d+)\s+Critical\s+(\d+)\s", line)
        if header:
            counts[header[1]] = int(header[2])
        elif line.startswith("Source Clock:"):
            source = line.partition(":")[2].strip()
        elif line.startswith("Destination Clock:"):
            destination = line.partition(":")[2].strip()
        elif re.match(r"^\s*\d+\s+CDC-\d+\s+Critical\s", line):
            fields = line.split()
            if not source or not destination:
                raise ValueError("Missing clock pair in CDC report")
            row = (source, destination, fields[1], fields[-2], fields[-1])
            if row in found:
                raise ValueError(f"Duplicate CDC finding {row}")
            found.add(row)
    if not found or Counter(row[2] for row in found) != counts:
        raise ValueError("CDC detail rows do not match severity summary")
    return found


def reset_rows(actual, targets):
    """Match the reported physical launch after both independent reset causes passed their gate."""
    causes = {POR + "released_reg/C", "button[0].stable_reg/C"}
    endpoints = {end for _, _, end in targets}
    matches = [row for row in actual if row[0] == "por" and row[4] in endpoints]
    if (len(matches) != len(targets) or {(r[1], r[2], r[4]) for r in matches} != targets or
            any(r[3] not in causes for r in matches)):
        raise ValueError("Missing, duplicate or unverified reset launch in routed CDC inventory")
    return set(matches)


def sram_rows(pins, actual, main_sram_kib=16):
    if main_sram_kib not in (16, 32):
        raise ValueError(f"Unsupported main SRAM size: {main_sram_kib} KiB")
    main = "core/soc/digital/memory/outputs_memory"
    retained = "core/soc/digital/subsystem/retained/memory"
    counts = {main if n == 0 else f"{main}_{n}": 1024 for n in range(main_sram_kib // 4)}
    counts[retained] = 512
    seen = Counter()
    expected = set()
    reset_targets = set()
    for pin in pins:
        bank, _, leaf = pin.partition("/memory_ext/")
        if bank not in counts or not re.fullmatch(r"[^/]+/(DP|SP)\.(HIGH|LOW)/WE", leaf):
            raise ValueError(f"Unreviewed physical write-enable {pin}")
        seen[bank] += 1
        if bank == retained:
            clock, src, dest = "main8", "core/soc/digital/subsystem/debugger/dm/i_dm_csrs/dmcontrol_q_reg[ndmreset]/C", "aon"
        else:
            clock, src, dest = "aon", "core/soc/digital/subsystem/channels_1/channel/held_reg/C", "main8"
        expected.add((clock, dest, "CDC-13", src, pin))
        reset_targets.add((dest, "CDC-13", pin))
    expected.update(reset_rows(actual, reset_targets))
    if seen != counts or len(expected) != 2 * sum(counts.values()):
        raise ValueError("Incomplete physical SRAM inventory")
    return expected


def por_rows():
    count = [f"count_reg[{bit}]/CE" for bit in range(10)]
    history = "previous_reg[0]"
    found = set()
    for clock, src, data, clears in [
        ("aon", "core/soc/digital/subsystem/powerReset/control/active_reg/C",
         [*count, history + "/D", "released_reg/D"], [history, "released_reg"]),
        ("mmcm48", "board_up_reg/C", [*count, "released_reg/D"],
         ["powered_reg", "brown_reg", history, "released_reg"]),
    ]:
        for pin in data:
            found.add((clock, "por", "CDC-1", src, POR + pin))
        for cell in clears:
            found.add((clock, "por", "CDC-7", src, POR + cell + "/CLR"))
    return found


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(checkpoint, build_report, out, main_sram_kib=16, gazebo_crsf=False, gazebo_reloadable=False):
    if gazebo_reloadable and (not gazebo_crsf or main_sram_kib!=32):
        raise ValueError("Reloadable qualification requires the 32 KiB streaming fixture")
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    vivado = shutil.which("vivado")
    if not vivado:
        raise FileNotFoundError("Vivado is required for physical qualification")
    before = digest(checkpoint)

    def command(args, log, cwd=out):
        with (out / log).open("w") as stream:
            subprocess.run(args, cwd=cwd, check=True, stdout=stream, stderr=subprocess.STDOUT)

    def tcl(script):
        return [vivado, "-mode", "batch", "-nojournal", "-nolog", "-source",
                str(HERE / script), "-tclargs", str(checkpoint)]

    command([*tcl("inventory.tcl"), str(main_sram_kib)], "inventory.log")
    actual = rows(out / "cdc.rpt")
    if actual != rows(build_report):
        raise ValueError("Routed checkpoint differs from the implementation CDC report")
    try:
        command([sys.executable, "-B", HERE / "board_phase" / "run.py",
                 checkpoint, out / "board-phase"], "board-phase.log")
    except (OSError, subprocess.SubprocessError):
        (out / "result.json").write_text(json.dumps({
            "checkpoint_sha256": before, "main_sram_kib": main_sram_kib, "errors": {"board_phase": "See board-phase.log"},
            "counts": {}, "unwaived": sorted(actual),
        }, indent=2) + "\n")
        raise

    def group(name):
        if name == "por":
            command(tcl("por.tcl"), "por.log")
            if "PASS routed POR timing for startup and live threshold selection" not in (out / "por.log").read_text().splitlines():
                raise ValueError("Missing POR timing result")
            return por_rows()
        if name == "sram":
            command([sys.executable, HERE / "sram_qualify.py", checkpoint, out / name,
                     "--main-sram-kib", str(main_sram_kib)], "sram.log")
            return sram_rows((out / "write-enables.txt").read_text().splitlines(), actual, main_sram_kib)
        command([sys.executable, HERE / name / "run.py", checkpoint, out / name], name + ".log")
        found = {tuple(row) for row in json.loads((out / name / "covered.json").read_text())}
        if name == "interfaces" and gazebo_crsf:
            command([sys.executable, ROOT / "dv/flight/gazebo/stream_wake.py", checkpoint, out / "crsf-wake"], "crsf-wake.log")
            found.update(tuple(r) for r in json.loads((out / "crsf-wake/covered.json").read_text()))
        if name == "interfaces" and gazebo_reloadable:
            command([sys.executable, ROOT / "dv/flight/gazebo/reload_reset.py", checkpoint, out / "reload-reset"], "reload-reset.log")
            # The exact loader assertion, release and metastability aperture are
            # timed on this same routed image, in addition to the physical button.
            loader_row = ("mmcm48","por","CDC-7","gazebo_hil/extraEvent_imageLoader/held_reg/C","button[1].captured_reg/PRE")
            if loader_row not in actual:
                raise ValueError("Missing expected physical loader-to-brownout CDC row")
            found.add(loader_row)
        return found

    covered, errors = {}, {}
    names = ["sram", "por", "interfaces", "control", "roots"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        checks = {name: pool.submit(group, name) for name in names}
        for name, future in checks.items():
            try:
                reviewed = future.result()
                if reviewed - actual:
                    raise ValueError(f"Evidence names findings absent from this route: {sorted(reviewed - actual)[:2]}")
                covered[name] = reviewed
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                errors[name] = str(error)
    missing = sorted(actual - set().union(*covered.values()))
    report = {"checkpoint_sha256": before, "main_sram_kib": main_sram_kib, "counts": {k: len(v) for k, v in covered.items()},
              "errors": errors, "unwaived": missing}
    if gazebo_reloadable:
        report["required_fixture_release"]="gazebo-reloadable-bmi270-crsf-pwm9"
    (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    if missing or errors or digest(checkpoint) != before:
        raise ValueError(f"Routed signoff incomplete: {len(missing)} unwaived rows; see {out / 'result.json'}")
    print(f"PASS {len(actual)} critical CDC findings covered on checkpoint {before}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--main-sram-kib", type=int, choices=(16, 32), default=16)
    parser.add_argument("--gazebo-crsf", action="store_true")
    parser.add_argument("--gazebo-reloadable", action="store_true")
    args = parser.parse_args()
    run(args.checkpoint.resolve(strict=True), args.report.resolve(strict=True), args.output.resolve(), args.main_sram_kib, args.gazebo_crsf,args.gazebo_reloadable)
