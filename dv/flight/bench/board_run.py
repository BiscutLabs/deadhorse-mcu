"""Collect a fresh, CRC-checked F01 result from the physical J13 UART."""
import argparse
import binascii
import hashlib
import json
from pathlib import Path
import secrets
import struct
import time

def inspect_wire(wire, expected, nonce):
    divider = {"fixed": 1, "float": 2}[expected["profile"]]
    reads = 6 * divider
    records = bytes((frame+3*i)&255 for frame in range(reads) for i in range(64))
    if len(wire) != len(records) + 4*(14+reads):
        raise ValueError(f"incomplete board response: received {len(wire)} bytes")
    if wire[:len(records)] != records:
        raise ValueError("recorder data, order or framing mismatch")
    receipt = wire[len(records):]
    words = struct.unpack(f"<{14+reads}I", receipt)
    if (words[:5]!=(0x42313046,nonce,reads,2*reads,expected["digest"]) or words[-2]!=8000000 or
            binascii.crc32(receipt[:-4])!=words[-1]):
        raise ValueError("identity, challenge, IRQ count, control digest or CRC mismatch")
    transfers = words[6:6+reads]
    calls = words[6+reads:-2]
    return dict(profile=expected["profile"], samples=reads,
                  irq_entries=words[3], command_digest=words[4], max_frame_cycles=words[5],
                  request_to_dma_idle_cycles=list(transfers), control_cycles=list(calls),
                  recorder_wire_bytes=len(records), expected_flash_sha256=expected["sha256"],
                  control_meets_deadline=all(0<t<8000*divider for t in (*calls, words[5])),
                  control_matches_native=True, spi_upper_bound_meets_deadline=all(0<t<1200 for t in transfers),
                  received_sha256=hashlib.sha256(wire).hexdigest(), nonce=nonce)


def capture(port, expected, path):
    import serial

    reads = {"fixed": 6, "float": 12}[expected["profile"]]
    size = 64*reads + 4*(14+reads)
    nonce = secrets.randbits(32)
    with serial.Serial(port, 921600, timeout=0.2, write_timeout=2) as uart:
        uart.reset_input_buffer()
        uart.write(b"G"+struct.pack("<I",nonce))
        uart.flush()
        end = time.monotonic() + 5
        wire = bytearray()
        while time.monotonic()<end and len(wire)<size:
            wire += uart.read(size-len(wire))
    path.with_suffix(".wire").write_bytes(wire)
    result = inspect_wire(wire, expected, nonce)
    result.update(target="physical Nexys Video", port=port)
    path.write_text(json.dumps(result,indent=2)+"\n")
    print(result)
    if not result["control_meets_deadline"]:
        raise ValueError("control work exceeded its measured frame budget")
    if not result["spi_upper_bound_meets_deadline"]:
        raise ValueError("the software-observed DMA bound does not establish a sub-150-us SRAM write")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("port")
    p.add_argument("--expected",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    output=args.output.resolve()
    output.relative_to(Path(__file__).resolve().parents[3]/"build")
    raw = output.with_suffix(".wire")
    if output == raw or output.exists() or raw.exists():
        raise FileExistsError("choose distinct, fresh receipt and capture paths")
    capture(args.port,json.loads(args.expected.read_text()),output)
