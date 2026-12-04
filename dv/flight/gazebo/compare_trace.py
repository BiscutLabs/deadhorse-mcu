"""Replay a complete external RTL or FPGA observation in native flight software."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from audit_capture import check as audit_capture

ROOT = Path(__file__).resolve().parents[3]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(capture, sil_receipt):
    native = json.loads(sil_receipt.read_bytes())
    meta = json.loads((capture / "result.json").read_bytes())
    target = meta["target"]
    if target not in ("rtl", "fpga"):
        raise ValueError("comparison needs externally measured RTL or FPGA pulses")
    fw = meta["qualification"]["firmware_flash_sha256"] if target == "fpga" else meta["flash_sha256"]
    exe = Path(native["native_executable"]).resolve(strict=True)
    exe.relative_to(ROOT / "build")
    if native["result"] != "pass" or native["native_sha256"] != sha(exe) or fw != native["flash_sha256"]:
        raise ValueError("SIL proof and external capture refer to different firmware or executable")
    # On FPGA this decodes the saved J13 traffic, reconciling sent IMU bytes
    # and observed SPI and PWM with the saved JSON. It also checks time order.
    audit = audit_capture(capture)
    rows = [json.loads(line) for line in (capture / "trace.jsonl").read_bytes().splitlines()]
    stim = "".join(" ".join(map(str, r["imu_counts"]))+"\n" for r in rows)
    result = subprocess.run([exe], input=stim+"quit\n", timeout=120, check=True,
                            text=True, capture_output=True)
    lines = result.stdout.splitlines()
    if not lines or lines[0] != "READY" or len(lines) != 1+len(rows):
        raise ValueError("SIL produced an incomplete replay")
    # Board edge observations have 1 us resolution. The RTL peer checks exact
    # 96 MHz timing edges, so each RTL value must match exactly.
    tolerance = 1 if target == "fpga" else 0
    counts = [0]*9
    maximum = [0]*9
    first_failure = None
    for seq, (line, row) in enumerate(zip(lines[1:], rows, strict=True)):
        fields = line.split()
        if fields[:2] != ["PWM", str(seq)] or len(fields) != 11:
            raise ValueError(f"malformed native result at frame {seq}")
        for ch, (expected, observed) in enumerate(zip(map(int, fields[2:]), row["board"]["width_us"], strict=True)):
            error = abs(expected - observed)
            maximum[ch] = max(maximum[ch], error)
            if error > tolerance:
                counts[ch] += 1
                if first_failure is None:
                    first_failure = dict(frame=seq, channel=ch, native_us=expected, measured_us=observed)
    return dict(result="pass" if not any(counts) else "fail", target=target, audit=audit,
                sil_sha256=native["native_sha256"], flash_sha256=fw, trace_sha256=meta["trace_sha256"],
                tolerance_us=tolerance, compared_widths=9*len(rows), mismatches_by_channel=counts,
                max_error_us_by_channel=maximum, first_failure=first_failure)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--sil-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    for path in (args.capture, args.sil_receipt, args.output):
        path.resolve().relative_to(ROOT / "build")
    report = compare(args.capture, args.sil_receipt)
    content = json.dumps(report, indent=2)
    with args.output.open("x") as dest:
        dest.write(content+"\n")
    print(content)
    raise SystemExit(report["result"] != "pass")
