"""Capture the F01 fixed-point sequence/CRC test over J13 or verify an RTL wire file."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import struct
import time
import zlib

BUILD = Path(__file__).resolve().parents[3] / "build"
PREFIX = bytes(3*i for i in range(48))
BOUNDARY_TX = bytes.fromhex("26 48 93 ad f2 13 5d 70 d1 67 42 fe 8b 30 95 1c")


def record_wire(port, path, frames, nonce, unified=False):
    import serial

    remaining = frames*64 + (72 if unified else 40)
    with path.open("xb") as raw, serial.Serial(port, 921600, timeout=0.5, write_timeout=2) as uart:
        uart.reset_input_buffer()
        start = last = time.monotonic()
        uart.write(b"G" + struct.pack("<I", nonce))
        uart.flush()
        while remaining:
            data = uart.read(min(32768, remaining))
            now = time.monotonic()
            if data:
                raw.write(data)
                remaining -= len(data)
                last = now
            if now-last > 5 or now-start > frames/1000 + 10:
                raise ValueError(f"UART stopped or ran late with {remaining} bytes outstanding")
        return now-start


def validate_native(expected, native):
    frames = expected["stream_frames"]
    if expected["profile"] != "fixed" or not 6 <= frames <= 600000:
        raise ValueError("unsupported stream image")
    if (len(native) != 4*frames or hashlib.sha256(native).hexdigest() != expected["native_trace_sha256"]
            or struct.unpack_from("<I", native, len(native)-4)[0] != expected["digest"]):
        raise ValueError("native control trace length, identity or final digest")


def inspect_stream(path, expected, nonce, native):
    validate_native(expected, native)
    frames = expected["stream_frames"]
    previous = None
    span = wraps = jitter = 0
    late_publications = 0
    last_digest = prior_digest = 0
    unified = expected.get("sram_layout") == "unified"
    trailer_length = 56 if unified else 40
    with path.open("rb") as stream:
        if unified and stream.read(len(BOUNDARY_TX)) != BOUNDARY_TX:
            raise ValueError("DMA TX across the original 16 KiB boundary failed")
        for sequence in range(frames):
            record = stream.read(64)
            if len(record) != 64 or record[:48] != PREFIX:
                raise ValueError(f"short or damaged payload at record {sequence}")
            ident, stamp, published, crc = struct.unpack_from("<4I", record, 48)
            if ident != sequence or crc != zlib.crc32(record[:-4]):
                raise ValueError(f"sequence or CRC at record {sequence}")
            # The compare precedes the next rollover. A control job can still
            # occupy the final part of its 8000-cycle window at that compare.
            if published != last_digest:
                if sequence == 0 or published != prior_digest:
                    raise ValueError(f"control publication at record {sequence} disagrees with native replay")
                late_publications += 1
            prior_digest, last_digest = last_digest, struct.unpack_from("<I", native, 4*sequence)[0]
            if previous is not None:
                delta = (stamp-previous) & 0xffffffff
                if delta == 0:
                    raise ValueError(f"repeated timestamp at record {sequence}")
                span += delta
                wraps += stamp < previous
                jitter = max(jitter, abs(span - sequence*8000))
                if jitter >= 8000:
                    raise ValueError(f"record {sequence} drifted by a full service period")
            previous = stamp
        receipt = stream.read(trailer_length+1)
    if len(receipt) != trailer_length or zlib.crc32(receipt[:-4]) != int.from_bytes(receipt[-4:], "little"):
        raise ValueError("wrong final length or receipt CRC")
    magic, challenge, count, irq, digest, frame, transfer, call, clock = struct.unpack_from("<9I", receipt)
    if (magic, challenge, count, irq, digest, clock) != (
            0x55313046 if unified else 0x53313046, nonce, frames, frames*2, expected["digest"], 8000000):
        raise ValueError("receipt identity, count, interrupts, control digest or clock")
    memory = {}
    if unified:
        proof, guard, rx_hash, tx = struct.unpack_from("<4I", receipt, 36)
        if (proof != nonce ^ 0x20004008 ^ 0x3a5 or guard != nonce ^ 0x95ac3143
                or tx != expected["recorder_queue_address"] or not 0x20004000 <= tx <= 0x20007800-2048):
            raise ValueError("upper instruction, independent bank sentinel or recorder placement")
        memory = dict(upper_challenge=proof, upper_guard=guard, boundary_tx_bytes=len(BOUNDARY_TX),
                      recorder_queue_address=tx, spi_rx_address=0x20007010, spi_reference_fnv=rx_hash)
    return dict(**memory, frames=frames, irq_entries=irq, control_digest=digest, nonce=nonce,
                records_matching_older_publication=late_publications,
                verified_record_bytes=64*frames, first_to_last_cycles=span, counter_wraps=wraps,
                peak_timestamp_deviation_cycles=jitter, bytes_per_second=(frames-1)*64*clock/span,
                max_frame_cycles=frame, max_control_cycles=call, max_transfer_cycles=transfer,
                control_meets_deadline=0 < frame < 8000 and 0 < call < 8000,
                spi_upper_bound_meets_deadline=0 < transfer < 1200)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--port")
    source.add_argument("--rtl-wire", type=Path)
    source.add_argument("--captured-wire", type=Path, help="recheck stored bytes with their original challenge")
    parser.add_argument("--nonce", type=lambda text: int(text, 0), help="challenge in the original capture receipt")
    parser.add_argument("--expected", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.captured_wire) != (args.nonce is not None):
        parser.error("--captured-wire and --nonce must be supplied together")
    out = args.output.resolve()
    out.relative_to(BUILD)
    if out.exists():
        raise FileExistsError(out)
    expected = json.loads(args.expected.read_bytes())
    nonce = secrets.randbits(32) if args.port else (args.nonce if args.captured_wire else 0xbc438201)
    wire = out.with_suffix(".wire") if args.port else (args.captured_wire or args.rtl_wire).resolve()
    wire.relative_to(BUILD)
    if wire == out or (args.port and wire.exists()):
        raise ValueError("choose distinct, fresh receipt and capture paths")
    target = "physical Nexys Video" if args.port else ("saved wire replay" if args.captured_wire else "RTL")
    result = dict(status="failed", target=target,
                  port=args.port, nonce=nonce, flash_sha256=expected["sha256"],
                  wire=str(wire.relative_to(BUILD)))
    try:
        native = (args.expected.parent / "native-control.u32le").read_bytes()
        if args.port:
            validate_native(expected, native)
            result["capture_seconds"] = record_wire(args.port, wire, expected["stream_frames"], nonce,
                                                    expected.get("sram_layout") == "unified")
        result.update(inspect_stream(wire, expected, nonce, native))
        if not result["control_meets_deadline"] or not result["spi_upper_bound_meets_deadline"]:
            raise ValueError("sampled control or transfer deadline")
        result["status"] = "pass"
    except (OSError, ValueError) as error:
        result["error"] = str(error)
    finally:
        if wire.is_file():
            with wire.open("rb") as raw:
                result["wire_sha256"] = hashlib.file_digest(raw, "sha256").hexdigest()
        out.write_text(json.dumps(result, indent=2)+"\n")
    print(result, flush=True)
    return int(result["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
