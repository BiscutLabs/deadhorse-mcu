"""Exercise the production boot firmware on the physical board's J13 UART."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "dv/soc/boot"))
from wire_protocol import replies, request


def check(port, main_sram_kib=16):
    if main_sram_kib not in (16, 32):
        raise ValueError("unsupported main SRAM geometry")
    import serial
    base = 0x20000000 + main_sram_kib*1024 - 0x680
    pattern = bytes((i * 19) % 256 for i in range(32))
    sequence = 0x4100
    with serial.Serial(port, 115200, timeout=2, write_timeout=2) as uart:
        uart.reset_input_buffer()

        def exchange(op, address, data=b""):
            nonlocal sequence
            sequence += 1
            uart.write(request(op, sequence, address, data))
            uart.flush()
            response, = replies(uart.read_until(b"\0", 512))
            if (response["op"], response["seq"], response["address"]) != (op, sequence, address):
                raise ValueError("reply did not match the command")
            return response["payload"]

        def read():
            result = bytearray()
            for i in range(0, len(pattern), 4):
                response = exchange(1, base+i)
                if len(response) != 5 or response[0]:
                    raise ValueError("staging read failed")
                result.extend(response[1:])
            return bytes(result)

        def write(data):
            if exchange(3, base, data) != b"\0" + len(data).to_bytes(2, "little"):
                raise ValueError("staging write failed")

        if exchange(5, 0) != bytes.fromhex("00014448303517010000"):
            raise ValueError("wrong discovery response")
        if main_sram_kib == 32 and exchange(1, 0x20003980) != b"\x02":
            raise ValueError("old recovery staging window did not return DENIED")
        saved = read()
        # Ensure the original contents differ for the host comparison.
        if saved == pattern:
            pattern = bytes(b ^ 0xff for b in pattern)
        try:
            write(pattern)
            if read() != pattern:
                raise ValueError("staging block readback mismatch")
            if exchange(2, base, bytes.fromhex("ffeeddcc05")) != b"\0":
                raise ValueError("masked staging write failed")
            masked = bytearray(pattern)
            masked[0], masked[2] = 0xff, 0xdd
            if read() != masked:
                raise ValueError("byte-enable readback mismatch")
            if exchange(1, base + 256) != b"\x02":
                raise ValueError("out-of-window read did not return DENIED")
        finally:
            write(saved)
            if read() != saved:
                raise ValueError("original staging contents were not restored")
    return dict(target="physical Nexys Video", port=port, firmware="production ROM DH05",
                main_sram_kib=main_sram_kib, staging_address=base,
                staging_bytes=len(pattern), masked_write_verified=True, denied_read_verified=True,
                restored_sha256=hashlib.sha256(saved).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port")
    parser.add_argument("--main-sram-kib", type=int, choices=(16, 32), default=16)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.relative_to(ROOT / "build")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as file:
        result = check(args.port, args.main_sram_kib)
        json.dump(result, file, indent=2)
        print(result)
