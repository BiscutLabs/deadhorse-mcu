"""Check both boot epochs against the board contract using the sealed simulator logs."""
import argparse
import hashlib
import json
from pathlib import Path

# Independent host expectations from the GPIO stimulus and SocI1UsbSpec device descriptor.
GPIO_LEVELS = (1, 0, 0, 1, 1, 0, 1)
DEVICE = bytes.fromhex("12 01 00 02 02 00 00 08 00 00 00 00 10 01 00 00 00 01")


def expected_epoch(epoch):
    prefix = f"WIRE epoch={epoch} "
    return [prefix + "reset_gpio_bias=010 observed=010",
            *(prefix + f"gpio0={level} gpio2={level}" for level in GPIO_LEVELS),
            prefix + f"descriptor={DEVICE.hex()} crc16=valid", prefix + "status=ACK"]


def verify(simulation, primary_only):
    receipt = json.loads((simulation / "result.json").read_bytes())
    if receipt["status"] != "pass":
        raise ValueError("Incomplete package simulation")

    def log_for(case):
        name = case + ".log"
        raw = (simulation / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != receipt["artifact_sha256"][name]:
            raise ValueError(f"Changed package log: {name}")
        return raw.decode().splitlines()

    modes = (0,) if primary_only else (0, 1)
    cases = {f"application-hf{hf}-aon{hf}-bypass{hf}-low" for hf in modes}
    if cases != {case for case in receipt["cases"] if case.startswith("application-")}:
        raise ValueError("Unexpected application clock cases")
    for case in sorted(cases):
        observed = [line for line in log_for(case) if line.startswith("WIRE ")]
        if observed != expected_epoch(0) + expected_epoch(1) or receipt["cases"][case] != observed:
            raise ValueError(f"Incomplete or incorrect external observations: {case}")

    bad_device = bytearray(DEVICE)
    bad_device[8] = 1
    for fault, message, evidence in (
        ("gpio-fault", "GPIO0 to GPIO2 pad echo mismatch", expected_epoch(0)[:1]),
        ("descriptor-fault", "USB device descriptor mismatch",
         expected_epoch(0)[:-2] + [f"WIRE epoch=0 descriptor={bad_device.hex()} crc16=valid"]),
    ):
        lines = log_for(fault)
        if lines[-1:] != [message] or [s for s in lines if s.startswith("WIRE ")] != evidence:
            raise ValueError(f"Fault did not reach its specified package check: {fault}")
    print(f"PASS external observations at both epochs in {len(cases)} clock case(s), and both targeted faults")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("simulation", type=Path)
    p.add_argument("--primary-only", action="store_true")
    a = p.parse_args()
    verify(a.simulation, a.primary_only)
