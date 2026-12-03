"""Validate the production ROM discovery frame on the board's USB-UART bridge."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "dv/soc/boot"))
from wire_protocol import replies, request


def discover(port):
    import serial
    expected = [dict(op=5, seq=1, address=0, payload=bytes.fromhex("00014448303517010000"))]
    with serial.Serial(port, 115200, timeout=2, write_timeout=2) as uart:
        uart.reset_input_buffer()
        uart.write(request(5, 1))
        uart.flush()
        frame = uart.read_until(b"\0", 512)
    if replies(frame) != expected:
        raise ValueError(f"ROM discovery mismatch: {frame.hex()}")
    print("PASS production ROM discovery, DH05 capability 0x117")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port")
    discover(parser.parse_args().port)
