"""Collect a fresh, CRC-checked F01 result from the physical J13 UART."""
import argparse
import binascii
import hashlib
import json
from pathlib import Path
import secrets
import struct
import time

import serial


def capture(port, expected, path):
    nonce = secrets.randbits(32)
    with serial.Serial(port, 921600, timeout=0.2, write_timeout=2) as uart:
        uart.reset_input_buffer()
        uart.write(b"G"+struct.pack("<I",nonce))
        uart.flush()
        end = time.monotonic() + 5
        wire = bytearray()
        while time.monotonic()<end and len(wire)<464:
            wire += uart.read(464-len(wire))
    path.with_suffix(".wire").write_bytes(wire)
    if len(wire)!=464:
        raise ValueError(f"expected six records and 80-byte receipt, received {len(wire)} bytes")
    records=bytes((frame+3*i)&255 for frame in range(6) for i in range(64))
    if wire[:384]!=records:
        raise ValueError("recorder data, order or framing mismatch")
    words=struct.unpack("<20I",wire[384:])
    if (words[:5]!=(0x42313046,nonce,6,12,expected["digest"]) or words[18]!=8000000 or
            binascii.crc32(wire[384:-4])!=words[-1]):
        raise ValueError("identity, challenge, IRQ count, control digest or CRC mismatch")
    result = dict(target="physical Nexys Video", port=port, profile="fixed", samples=6,
                  irq_entries=words[3], command_digest=words[4], max_frame_cycles=words[5],
                  request_to_dma_idle_cycles=list(words[6:12]), control_cycles=list(words[12:18]),
                  recorder_wire_bytes=384, expected_flash_sha256=expected["sha256"],
                  control_matches_native=True, spi_upper_bound_meets_deadline=max(words[6:12])<1200,
                  received_sha256=hashlib.sha256(wire).hexdigest(), nonce=nonce)
    path.write_text(json.dumps(result,indent=2)+"\n")
    print(result)
    if not (0<words[5]<8000 and all(0<t<8000 for t in words[12:18])):
        raise ValueError("control work exceeded its measured frame budget")
    if not all(0<t<1200 for t in words[6:12]):
        raise ValueError("the software-observed DMA bound does not establish a sub-150-us SRAM write")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("port")
    p.add_argument("--expected",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    output=args.output.resolve()
    output.relative_to(Path(__file__).resolve().parents[3]/"build")
    if output.exists() or output.with_suffix(".wire").exists():
        raise FileExistsError("choose a new capture path")
    capture(args.port,json.loads(args.expected.read_text()),output)
