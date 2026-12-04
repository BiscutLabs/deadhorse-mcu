"""Boot two standalone PWM test programs over J13 on one FPGA configuration."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import time

import firmware_upload as loader
from realtime_audit import packets
from run import program
from stream_link import StreamLink, observation
import stream_wire as wire


def blank_or_partial(port, folder, fixture_id, interrupt):
    with (folder / "control.wire").open("xb") as raw, StreamLink(port, raw, acquire_session=True) as link:
        loader.exchange(link, wire.START, 1)
        identity = loader.exchange(link, wire.FLASH_IDENT, 2)
        if identity["data"] != fixture_id:
            raise ValueError("unexpected fixture identity on the wire")
        if interrupt:
            loader.exchange(link, wire.FLASH_BEGIN, 3)
            loader.exchange(link, wire.FLASH_WRITE, 0, bytes(range(16)))
        info = loader.exchange(link, wire.FLASH_INFO, 4)
        if not info["holding_reset"] or info["next_block"] != int(interrupt):
            raise ValueError("empty or partial flash failed to hold the processor in reset")
        link.send(wire.encode(wire.FLASH_BOOT, link.session, 5, struct.pack("<I", info["checksum"])))
        denied = link.receive(2)
        if (denied is None or denied.get("command") != wire.FLASH_BOOT or denied["seq"] != 5 or
                denied["status"] != 2 or not denied["holding_reset"]):
            raise ValueError("incomplete image was not rejected at boot")
        return info


def observe_program(port, folder, widths):
    path = folder / "pins.wire"
    with path.open("xb") as raw, StreamLink(port, raw, acquire_session=True) as link:
        session = link.session
        loader.exchange(link, wire.START, 1)
        # GO enables the recorder. These two programs use the timers alone.
        link.send(wire.imu(session, 1, 0, 0, (0, 0, 2048, 0, 0, 0)))
        link.send(wire.encode(wire.GO, session, 2))
        until = time.monotonic() + 10
        complete = 0
        try:
            while complete < 8 and time.monotonic() < until:
                row = link.receive(.1)
                if row and row["kind"] == "pwm" and row["valid_mask"] == 511:
                    complete += 1
        finally:
            link.send(wire.encode(wire.STOP, session, 3))
            until = time.monotonic() + 2
            while time.monotonic() < until:
                row = link.receive(.1)
                if row and row["kind"] == "status" and row["seq"] == 3:
                    break
            else:
                raise TimeoutError("recorder did not acknowledge stop")
            # A pin frame already queued on the FPGA may follow the STOP reply.
            while link.receive(.04) is not None:
                if time.monotonic() >= until:
                    raise TimeoutError("recorder continued emitting after STOP")

    observations = [observation(p) for _, p in packets(path, b"R", session, acquire_session=True)]
    pulses = [r for r in observations if r["kind"] == "pwm" and r["valid_mask"] == 511]
    if len(pulses) < 8:
        raise ValueError("fewer than eight complete nine-channel frames after ROM release")
    for row in pulses:
        if (row["oe_mask"] != 511 or any(abs(a - b) > 1 for a, b in zip(row["width_us"], widths, strict=True))
                or any(abs(t - 4000) > 1 for t in row["period_us"])):
            raise ValueError(f"measured pins differ from standalone application's signature: {row}")
    return dict(session=session, frames=len(pulses), first=pulses[0], last=pulses[-1],
                wire_sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def run(args):
    folder = args.output.resolve()
    folder.relative_to(loader.BUILD)
    folder.mkdir(parents=True, exist_ok=False)
    release = json.loads(args.bench_release.read_bytes())
    identities = []
    for path in (args.first, args.second):
        original = path.read_bytes()
        backed = loader.backing_image(original)
        identities.append((hashlib.sha256(original).hexdigest(), hashlib.sha256(backed).hexdigest()))
    if identities[0][1] == identities[1][1] or args.first_widths == args.second_widths:
        raise ValueError("provide distinct programs with distinguishable pin signatures")
    report = dict(status="failed", fixture_id=release["fixture_id"], release_bit_sha256=release["bitstream_sha256"],
                  configuration_count=0, runs=[])
    try:
        if args.configure:
            programmed = program(args.bench_release.parent / "flight-bench.bit", folder, reloadable_release=args.bench_release)
            report["programmed_bit_sha256"] = programmed["bit_sha256"]
            report["configuration_count"] = 1
            report["fresh_configuration"] = blank_or_partial(args.port, folder, release["fixture_id"], False)
        for n, (path, widths) in enumerate(((args.first, args.first_widths), (args.second, args.second_widths),
                                           (args.first, args.first_widths))):
            sub = folder / f"boot-{n + 1}"
            sub.mkdir()
            if n == 1:
                report["interrupted_install"] = blank_or_partial(args.port, sub, release["fixture_id"], True)
            started = time.monotonic()
            receipt = loader.prepare(args.port, sub, args.bench_release, path)
            elapsed = time.monotonic() - started
            if (receipt["source_flash_sha256"], receipt["flash_sha256"]) != identities[n % 2]:
                raise ValueError("test application changed after the image pair was identified")
            report["runs"].append(dict(image=receipt["flash_sha256"], loader_session=receipt["session"], loader_seconds=elapsed,
                                       pins=observe_program(args.port, sub, widths)))
        report["status"] = "passed"
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        (folder / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bench-release", type=Path, required=True)
    parser.add_argument("--port", default="COM3")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--configure", action="store_true", help="set up the volatile FPGA once at the start")
    for name in ("first", "second"):
        parser.add_argument("--" + name, type=Path, required=True)
        parser.add_argument("--" + name + "-widths", type=int, nargs=9, required=True)
    print(json.dumps(run(parser.parse_args()), indent=2))
