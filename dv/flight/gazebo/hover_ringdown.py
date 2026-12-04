"""Measure residual airframe attitude oscillation after the assisted pilot centers every axis."""
import argparse
from bisect import bisect_right
import hashlib
import json
import math
from pathlib import Path

from realtime_audit import packets, rc_channels, require
from stream_link import observation


STEP_NS = 2_000_000
SETTLE_NS = 3_000_000_000
MIN_WINDOW_NS = 1_000_000_000


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def board_frames(folder, meta):
    """Align physics with the actual receiver and completed SPI reads at each echoed PWM epoch."""
    receive, reads, pwm = [], [], {}
    epoch = meta["initial"]["time_us"]
    for _, packet in packets(folder/"uart.wire", b"R", meta["session"]):
        r = observation(packet)
        if r["kind"] == "rc":
            stamp = ((r["start_us"]-epoch) & 0xffffffff) + 620  # 26 bytes, 8N1, 420 kbaud
            receive.append((stamp, rc_channels(bytes.fromhex(r["frame"]))))
        elif r["kind"] == "spi":
            reads.append(((r["start_us"]-epoch) & 0xffffffff) + r["duration_us"])
        elif r["kind"] == "pwm":
            pwm[r["seq"]] = (((r["rise_us"]-epoch) & 0xffffffff), r["oe_mask"],
                             r["valid_mask"], r["width_us"])
    require(receive and reads and pwm, "missing physical receiver, SPI or PWM")
    times = [stamp for stamp, _ in receive]
    require(times == sorted(times) and reads == sorted(reads), "physical clock order")
    for r in rows(folder):
        if r["kind"] != "plant":
            continue
        s = r["state"]
        echo = s["applied_pwm_seq"]
        ch, healthy = None, False
        if echo:
            stamp, oe, valid, widths = pwm[echo]
            require(widths == s["pwm_us"] and bool(oe) == bool(s["output_enabled"]), "PWM echo mismatch")
            i, j = bisect_right(times, stamp)-1, bisect_right(reads, stamp)-1
            if i >= 0:
                ch = receive[i][1]
                healthy = (j >= 0 and stamp-reads[j] < 6000 and stamp-times[i] < 100_000 and
                           oe == valid == 511 and not s["link_stale"])
        yield s["sim_ns"], r["flight_s"], s["position"][2], s["quaternion_wxyz"], ch, (
            healthy and fresh_navigation(s["sim_ns"], s["pressure_sim_ns"], s["gnss_sim_ns"]))


def rows(folder):
    with (folder/"events.jsonl").open() as stream:
        for line in stream:
            yield json.loads(line)


def fresh_navigation(now, pressure, fix):
    return (pressure is not None and fix is not None and
            0 <= now-pressure < 80_000_000 and 0 <= now-fix < 150_000_000)


def native_frames(folder):
    start, last_radio, ch, previous_imu = None, None, None, None
    published = {0: [0]*9}
    for tick, r in enumerate(rows(folder)):
        stamp = r["sim_ns"]
        if start is None:
            start = stamp
        if r["radio"]:
            ch = rc_channels(bytes.fromhex(r["radio"]))
            last_radio = stamp
        require(published.get(r["applied_seq"]) == r["applied"], "native PWM echo mismatch")
        if tick % 2 == 0:
            published[tick//2+1] = r["pwm"]
        imu = r["imu_sim_ns"]
        require(imu <= stamp and (previous_imu is None or imu-previous_imu == STEP_NS),
                "missing or reordered native IMU")
        previous_imu = imu
        healthy = (last_radio is not None and stamp-last_radio < 100_000_000 and
                   r["oe"] and not r["stale"] and fresh_navigation(stamp, r["press_ns"], r["gnss_sim_ns"]))
        yield stamp, (stamp-start)*1e-9, r["position"][2], r["q"], ch, healthy


def angles(q):
    require(all(math.isfinite(v) for v in q) and abs(sum(v*v for v in q)-1) < 1e-5, "invalid quaternion")
    w, x, y, z = q
    return (math.degrees(math.atan2(2*(w*x+y*z), 1-2*(x*x+y*y))),
            math.degrees(math.asin(max(-1., min(1., 2*(w*y-z*x))))))


def evaluate(frames):
    """Count every complete eligible interval, including intervals ending at end-of-file."""
    windows = []
    last = since = None
    moved = False
    data = []

    def finish():
        if data and data[-1][0]-data[0][0] >= MIN_WINDOW_NS:
            windows.append(dict(start_s=data[0][1], end_s=data[-1][1], samples=len(data),
                                roll_pp_deg=max(s[2] for s in data)-min(s[2] for s in data),
                                pitch_pp_deg=max(s[3] for s in data)-min(s[3] for s in data),
                                height_pp_m=max(s[4] for s in data)-min(s[4] for s in data)))
        data.clear()

    for stamp, sec, z, quat, ch, healthy in frames:
        require(last is None or stamp-last == STEP_NS, "missing plant sample")
        require(math.isfinite(sec) and math.isfinite(z), "invalid plant time or height")
        last = stamp
        armed = ch is not None and ch[4] > 1400 and ch[5] > 1400
        airborne = z > .30
        neutral = armed and all(912 <= ch[i] <= 1072 for i in (0, 1, 3, 6))
        if not (airborne and armed):
            moved = False
        elif not neutral:
            moved = True
        if not (airborne and neutral and moved):
            finish()
            since = None
            continue
        if since is None:
            since = stamp
        # A failed sensor or actuator must never manufacture an apparently quiet period.
        require(healthy, "lost sensor or actuator observations during airborne neutral hold")
        if stamp-since >= SETTLE_NS:
            roll, pitch = angles(quat)
            data.append((stamp, sec, roll, pitch, z))
    finish()
    checks = dict(eligible_neutral_after_movement=bool(windows),
                  roll_pp_within_2deg=bool(windows) and all(w["roll_pp_deg"] <= 2 for w in windows),
                  pitch_pp_within_2deg=bool(windows) and all(w["pitch_pp_deg"] <= 2 for w in windows),
                  height_pp_within_10cm=bool(windows) and all(w["height_pp_m"] <= .10 for w in windows))
    return dict(status="passed" if all(checks.values()) else "failed", checks=checks, windows=windows)


def compare_windows(result, reference_windows):
    """Require the replay to cover every original hold at the corresponding pilot timestamp."""
    require(bool(reference_windows), "reference has no qualifying airborne neutral holds")
    # Allow one 100 ms GNSS update plus 50 ms of host/board start-phase difference.
    # Compare both boundaries so an unrelated moment of stable hover cannot qualify.
    allowed_s = .15
    actual = result["windows"]
    missing = [
        expected["start_s"] for expected in reference_windows
        if not any(abs(w["start_s"]-expected["start_s"]) <= allowed_s and
                   abs(w["end_s"]-expected["end_s"]) <= allowed_s for w in actual)
    ]
    checks = dict(result["checks"], all_reference_holds_observed=not missing)
    return dict(result, checks=checks, status="passed" if all(checks.values()) else "failed",
                missing_reference_hold_starts_s=missing)


def audit(folder):
    trace = folder/"events.jsonl"
    files = {"events.jsonl": digest(trace)}
    if (folder/"uart.wire").is_file():
        meta = json.loads((folder/"result.json").read_bytes())
        files["uart.wire"] = digest(folder/"uart.wire")
        require(all(meta[name+"_sha256"] == value for name, value in files.items()), "capture digest mismatch")
        firmware = meta["loader"]["flash_sha256"]
        target, frames = "FPGA", board_frames(folder, meta)
    else:
        inputs = json.loads((folder/"inputs.json").read_bytes())
        firmware = inputs["flash_sha256"]
        receipt = folder/"native-result.json"
        if receipt.exists():
            native = json.loads(receipt.read_bytes())
            require(native["events_sha256"] == files["events.jsonl"] and
                    native["native_sha256"] == inputs["native_sha256"], "native evidence identity mismatch")
        target, frames = "native", native_frames(folder)
    return dict(target=target, flash_sha256=firmware, files=files, **evaluate(frames))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--reference", type=Path, help="require all settled holds from this Xbox capture")
    args = parser.parse_args()
    result = audit(args.capture)
    if args.reference:
        reference = audit(args.reference)
        require(reference["target"] == "FPGA", "expected an original physical capture")
        result = compare_windows(result, reference["windows"])
        result["reference_files"] = reference["files"]
    report = json.dumps(result, indent=2)+"\n"
    if args.output:
        with args.output.open("x") as output:
            output.write(report)
    print(report, end="")
    raise SystemExit(result["status"] != "passed")
