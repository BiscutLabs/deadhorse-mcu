"""Independently reconcile a saved Gazebo trace with the J13 wire capture."""
import argparse
import binascii
import hashlib
import json
import math
from pathlib import Path
import struct
import sqlite3

from fixture_wire import CLEAR, POLL, SAMPLE, decode, REQUEST, BODY_BYTES, SYNC


def require(condition, message):
    if not condition:
        raise ValueError(message)


def require_rejection(function, expected):
    try:
        function()
    except ValueError as exc:
        require(expected in str(exc), f"Unexpected negative-control failure: {exc}")
        return
    raise ValueError("Negative control went undetected: " + expected)


def exchanges(path):
    previous = -1
    pending = None
    data = bytearray()
    with path.open("rb") as stream:
        while record := stream.read(11):
            require(len(record) == 11, "truncated wire record")
            direction, stamp, n = struct.unpack("<cQH", record)
            chunk = stream.read(n)
            require(len(chunk) == n and stamp >= previous, "invalid wire capture record")
            previous = stamp
            if direction == b"W":
                require(not pending and not data and chunk[:2] == SYNC and
                        len(chunk) == REQUEST.size + 4, "malformed or overlapping request")
                require(binascii.crc_hqx(chunk[2:-2], 0xffff) == int.from_bytes(chunk[-2:], "little"),
                        "request CRC")
                pending = REQUEST.unpack(chunk[2:-2])
            else:
                require(direction == b"R" and pending, "response has no request")
                data.extend(chunk)
                require(len(data) <= BODY_BYTES + 4, "unframed surplus response bytes")
                if len(data) == BODY_BYTES + 4:
                    reply = decode(data)
                    require(reply["token"] == pending[1] and not reply["errors"], "token or fixture error")
                    yield pending, reply
                    pending = None
                    data.clear()
        require(not pending and not data, "incomplete exchange at EOF")


def check_step(before, after, preceding, dt):
    require(after["sim_ns"] - before["sim_ns"] == dt and
            (preceding is None or before == preceding), "sensor timestamp or state discontinuity")


def check(capture, meta=None):
    if meta is None:
        meta = json.loads((capture / "result.json").read_bytes())
    trace = capture / "trace.jsonl"
    require(hashlib.sha256(trace.read_bytes()).hexdigest() == meta["trace_sha256"], "trace checksum")
    rows = [json.loads(line) for line in trace.read_bytes().splitlines()]
    require(len(rows) > 0 and len(rows) == meta["steps"], "trace length differs from receipt")
    wire = None
    if meta["target"] == "fpga":
        path = capture / "uart.wire"
        if "wire_sha256" in meta:
            with path.open("rb") as raw:
                require(hashlib.file_digest(raw, "sha256").hexdigest() == meta["wire_sha256"], "wire checksum")
        wire = iter(exchanges(path))
    previous = None
    previous_spi_count = None
    previous_spi_start = None
    if wire:
        request, reply = next(wire)
        require(request[0] == CLEAR and reply["depth"] == 0, "uncleared fixture")
        previous_spi_count = reply["spi_count"]
    dt = 10_000_000 if meta.get("scenario") == "transition" else 1_000_000
    for index, row in enumerate(rows):
        before, after = row["before"], row["after"]
        check_step(before, after, previous, dt)
        previous = after
        require(row["frame"] == index, "out-of-order trace")
        expected_impulse = meta["impulse_Nms"] if meta.get("scenario") == "hover" and index == 100 else 0
        require(row["impulse_Nms"] == expected_impulse, "missing or unexpected disturbance")
        # Independently encode the documented sensor ranges, axis order and byte order.
        raw = [round(x * (2048 / 9.80665)) for x in before["accel"]]
        raw += [round(x * (16.4 * 180 / math.pi)) for x in before["gyro"]]
        raw = [max(-32768, min(32767, x)) for x in raw]
        require(raw == row["imu_counts"], "sensor quantization or axis mismatch")
        if wire:
            request, reply = next(wire)
            require(request[:2] == (SAMPLE, (index+1) & 65535) and list(request[2:]) == raw,
                    "external sample differs from Gazebo")
            while True:
                request, reply = next(wire)
                require(request[0] == POLL, "missing PWM observation")
                if reply["time_us"] == row["board"]["time_us"]:
                    break
            require(reply["spi_seen"] and reply["consumed"] == ((index+1) & 65535) and
                    reply["spi_count"] == ((previous_spi_count+1) & 0xffffffff) and
                    reply["spi_bytes"] == struct.pack("<6h", *raw), "SPI consumption mismatch")
            previous_spi_count = reply["spi_count"]
            require(previous_spi_start is None or
                    0 < ((reply["spi_start_us"] - previous_spi_start) & 0xffffffff) < 2**31,
                    "SPI timestamp failed to advance")
            previous_spi_start = reply["spi_start_us"]
            require(reply["oe_mask"] == reply["valid_mask"] == 511, "disabled PWM outputs")
            span = (reply["spi_end_us"]-reply["spi_start_us"]) & 0xffffffff
            require(95 <= span < 150 and all(999 <= w <= 2001 for w in reply["width_us"]),
                    "SPI duration or PWM range mismatch")
            require(all(3998 <= p <= 4002 for p in reply["period_us"]) and
                    all(4100 <= ((t-reply["spi_end_us"]) & 0xffffffff) < 2**31 for t in reply["rise_us"]),
                    "PWM observation age or period mismatch")
            require(all(((reply["time_us"] - rise - width) & 0xffffffff) < 2**31
                        for rise, width in zip(reply["rise_us"], reply["width_us"])),
                    "snapshot precedes the recorded falling edge")
            require(dict(reply, spi_bytes=reply["spi_bytes"].hex()) == row["board"], "wire-to-trace mismatch")
        if row["board"]:
            applied = list(row["board"]["width_us"])
            if meta["actuator_wiring"] == "swap front motors":
                applied[0], applied[1] = applied[1], applied[0]
            require(applied == row["applied_pwm_us"], "plant did not receive the observed pulses")
    if wire and "input_loss" in meta:
        loss = meta["input_loss"]
        reference = rows[-1]["board"]
        last_live = None
        for req, rsp in wire:
            require(req[0] == POLL and rsp["spi_count"] == reference["spi_count"], "unexpected data during loss")
            age = (rsp["time_us"]-reference["spi_end_us"]) & 0xffffffff
            if rsp["oe_mask"] == 0:
                require(last_live is not None and 1_900_000 <= last_live < 2_050_000 and
                        2_000_000 <= age < 2_150_000 and age == loss["first_disabled_us"] and
                        last_live == loss["last_enabled_us"], "loss timing")
                break
            require(rsp["oe_mask"] == 511, "partial loss cutoff")
            last_live = age
        req, rsp = next(wire)
        token = (len(rows) + 1) & 0xffff
        require(loss["queued_token"] == token and req == (SAMPLE, token, 0, 0, 2048, 0, 0, 0) and
                rsp["depth"] == 1, "missing restart probe")
        req, rsp = next(wire)
        require(req[0] == POLL and rsp["oe_mask"] == 0 and rsp["depth"] == 1 and
                rsp["spi_count"] == reference["spi_count"] and rsp["time_us"] == loss["final_time_us"],
                "invalid latched-stop capture")
    if wire:
        require(next(wire, None) is None, "unexplained trailing board traffic")
    recording = (capture / "recording/state.tlog").resolve(strict=True)
    with sqlite3.connect(recording.as_uri() + "?mode=ro", uri=True) as db:
        require(db.execute("PRAGMA quick_check").fetchone() == ("ok",), "invalid Gazebo recording")
        topics = dict(db.execute("SELECT topics.name, COUNT(*) FROM messages JOIN topics "
                                 "ON messages.topic_id=topics.id GROUP BY topics.name"))
        require(topics.get("/recording/sdf", 0) > 0 and
                topics.get("/world/stallion_hil/changed_state", 0) > 1, "missing recorded scene states")
    first = rows[0]
    bad = dict(first["before"], sim_ns=first["before"]["sim_ns"] - 1_000_000)
    require_rejection(lambda: check_step(bad, first["after"], None, dt), "timestamp")
    return dict(frames=len(rows), target=meta["target"], timestamp_negative="rejected",
                sensor_frames_reconciled=len(rows) if wire else 0, recorded_topics=topics)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    print(json.dumps(check(parser.parse_args().capture), indent=2))
