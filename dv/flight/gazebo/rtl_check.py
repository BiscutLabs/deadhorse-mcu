"""Build the production RTL pin peer and check hover trim and roll correction."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from image_metrics import benchmark

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import io_measure


def check_wiring(rows):
    trim, positive, negative = [rows[index]["pwm_us"] for index in (0, 1, -1)]
    # Predict trim directly from the model's mass, arms, and static thrust.
    total = 2.5 * 9.80665 / 25 * 1000
    expected = [1000 + total * 5/14]*2 + [1000 + total * 2/7, 1000, 2000] + [1500]*4
    if max(abs(a-b) for a,b in zip(trim, expected, strict=True)) > 1:
        raise ValueError("trim differs from plant force / pitch balance")
    # A positive physical roll rate needs less left thrust in body FLU.
    if positive[0] >= positive[1] or negative[0] <= negative[1]:
        raise ValueError("roll correction has wrong direction")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--model", type=Path, help="existing unified 32 KiB FlightIoProbe build")
    group.add_argument("--rom", type=Path, help="build FlightIoProbe with this unified ABI3 ROM hex")
    parser.add_argument("--firmware", type=Path, required=True, help="directory from gazebo-hil/build.py")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stale", action="store_true", help="also simulate the full 2 s bench timeout")
    parser.add_argument("--benchmark", action="store_true", help="record passive timing, stack and pad metrics")
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(exist_ok=False, parents=True)
    app = args.firmware.resolve() / "board-app"
    model = args.model.resolve() if args.model else out / "model"
    if args.rom:
        model.mkdir()
        io_measure.model(model, args.rom.resolve())
    capture = out / "rtl-peer"
    io_measure.run(io_measure.peer_link_command(model, HERE / "rtl_peer.cpp", capture), out / "link.log")
    symbols = {s[2]: s[0] for line in (app / "symbols").read_text().splitlines()
               if len(s := line.split()) == 3}
    flash = app / "slot-a.flash"
    argv = [capture, flash, *[symbols[s] for s in ("read_registers", "hil_stop", "received")]]
    rows = []
    # Give the stateful notch and low-pass filters time to follow the reversal.
    samples = [[0, 0, 2048, gx, 0, 0] for gx in [0, 2400] + [-2400]*8]
    signs = len(samples)
    peer_args = list(argv)
    if args.benchmark:
        peer_args += [out / "timing.csv", *[symbols[s] for s in ("control_step", "__stack_top", "__stack_bottom")]]
        # Probe all axes, zero-g, accel gate rejection, and mixed rates without
        # altering the first ten samples used by the independent sign oracle.
        samples += [[0,0,0,0,0,0], [0,0,8192,0,0,0], [1024,-1024,2048,-550,430,33],
                    [-512,1024,1800,2500,-730,1300], [0,0,2048,0,0,0]]*3
    with (out / "peer.log").open("w") as log, (out / "peer.err").open("w") as errors:
        # Exercise Windows host-to-Linux-peer line endings as well as POSIX.
        started = time.monotonic()
        result = subprocess.run(peer_args, input="".join(" ".join(map(str,row))+"\n" for row in samples)
                                + ("stale\r\n" if args.stale else "quit\r\n"),
                                text=True, stdout=log, stderr=errors, timeout=1800 if args.stale else 600)
        peer_wall_seconds = time.monotonic()-started
    result.check_returncode()
    lines = (out / "peer.log").read_text().splitlines()
    stopped_us = None
    if args.stale:
        fields = lines.pop().split()
        if len(fields) != 2 or fields[0] != "STOP" or not 2_000_000 <= int(fields[1]) < 2_001_000:
            raise ValueError("stale PWM cutoff was not observed within one polling interval")
        stopped_us = int(fields[1])
    if not lines or lines[0] != "READY" or len(lines) != 1 + len(samples):
        raise ValueError("incomplete RTL capture")
    for seq, (line, sample) in enumerate(zip(lines[1:], samples, strict=True)):
        prefix, *fields = line.split()
        index, elapsed, *widths = map(int, fields)
        if prefix != "PWM" or index != seq or len(widths) != 9 or not 0 < elapsed < 1200:
            raise ValueError(f"invalid frame or BMI deadline: {line}")
        rows.append(dict(sequence=seq, bmi_counts=sample, transfer_cycles=elapsed, pwm_us=widths))
    check_wiring(rows[:signs])
    swapped = []
    for row in rows:
        widths = row["pwm_us"].copy()
        widths[0], widths[1] = widths[1], widths[0]
        swapped.append(dict(pwm_us=widths))
    try:
        check_wiring(swapped[:signs])
    except ValueError as exc:
        if "wrong direction" not in str(exc):
            raise
    else:
        raise ValueError("swapped-front-motor negative control escaped")
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    receipt = dict(result="pass", flash_sha256=sha(flash), pin_peer_sha256=sha(capture),
                   model_library_sha256=sha(model / "obj/VFlightIoProbe__ALL.a"),
                   peer_args=[str(p) for p in argv], frames=rows, swapped_front_motors="rejected",
                   stale_pwm_disable_since_spi_us=stopped_us,
                   source_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
    if args.benchmark:
        with (out / "timing.csv").open() as stream:
            receipt["benchmark"] = benchmark(stream, symbols, app, rows)
        receipt["benchmark"]["host_wall_seconds_including_rom_boot"] = peer_wall_seconds
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(f"RTL: {len(rows)} checked SPI/DMA and nine-PWM frames; swap rejected")


if __name__ == "__main__":
    main()
