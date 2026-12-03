"""Test the native CDC-ACM serial device after connecting the JC adapter."""
import argparse
import secrets


def main():
    import serial
    from serial.tools.list_ports import comports

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", help="Native CDC port created by plugging in JC")
    args = parser.parse_args()
    selected = next((p for p in comports() if p.device == args.port), None)
    if selected is None:
        parser.error(f"{args.port} is absent")
    if (selected.vid, selected.pid) != (0, 0):
        parser.error(f"Expected the prototype's 0000:0000 USB identity, found {selected.hwid}")
    with serial.Serial(args.port, 115200, timeout=3, write_timeout=3) as usb:
        usb.reset_input_buffer()
        # Cross byte, packet and inter-packet boundaries with non-text payloads.
        for count in (1, 15, 16, 17, 33, 64, 127):
            sent = secrets.token_bytes(count)
            usb.write(sent)
            usb.flush()
            got = usb.read(count)
            if got != sent:
                raise SystemExit(f"Echo mismatch for {count} bytes: sent {sent.hex()}, got {got.hex()}")
    print(f"PASS native CDC enumeration and seven binary echo transfers on {args.port}")


if __name__ == "__main__":
    main()
