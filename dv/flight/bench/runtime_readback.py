"""Read all 4096 upper-bank words after a completed FW14 run on J13."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import time
import zlib

from stream_run import BUILD, validate_native


def readback(port, expected_path, receipt, capture):
    import serial

    expected = json.loads(expected_path.read_bytes())
    completed = json.loads(receipt.read_bytes())
    if (expected.get("runtime_bytes") != 16384 or completed["target"] != "physical Nexys Video"
            or completed["status"] != "pass" or completed["port"] != port
            or completed["flash_sha256"] != expected["sha256"]):
        raise ValueError("expected the successful physical run of this runtime RAM image")
    native = (expected_path.parent/"native-control.u32le").read_bytes()
    validate_native(expected, native)
    count, nonce = completed["frames"], completed["nonce"]
    size = expected["runtime_bytes"]
    words = size // 4
    reference = bytearray(size)
    for i in range(words):
        last = count - 1 - ((count - 1 - i) % words)
        if last >= 0:
            reference[i*4:i*4+4] = native[last*4:last*4+4]
        else:
            struct.pack_into("<I", reference, i*4, nonce ^ ((i*0x9e3779b9) & 0xffffffff))
    with serial.Serial(port, 921600, timeout=0.4, write_timeout=2) as uart:
        uart.reset_input_buffer()
        uart.write(b"R")
        repeat = uart.read(40)
        if (len(repeat) != 40 or struct.unpack_from("<3I", repeat) != (0x53313046, nonce, count)
                or zlib.crc32(repeat[:-4]) != struct.unpack_from("<I", repeat, 36)[0]):
            raise ValueError("board challenge or receipt CRC changed")
        uart.write(b"M")
        raw = bytearray()
        end = time.monotonic() + 5
        while len(raw) < size and time.monotonic() < end:
            raw.extend(uart.read(size - len(raw)))
    with capture.open("xb") as stream:
        stream.write(raw)
    if raw != reference:
        at = next((i for i, (a,b) in enumerate(zip(raw, reference)) if a != b), len(raw))
        raise ValueError(f"runtime memory mismatch or truncated at byte {at}")
    return dict(words=words, highest_address=hex(expected["runtime_base"]+size-1),
                bytes_verified=len(raw), sha256=hashlib.sha256(raw).hexdigest(), nonce=nonce,
                capture=capture.name, receipt_sha256=hashlib.sha256(receipt.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--expected", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.resolve().relative_to(BUILD)
    if args.output.exists() or args.output.with_suffix(".bin").exists():
        parser.error("choose fresh output and capture paths")
    result = readback(args.port, args.expected, args.receipt, args.output.with_suffix(".bin"))
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2)
    print(result)
