"""Compile native hover SIL and compare all nine outputs with a passing RTL pin capture."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[3]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware", type=Path, required=True)
    parser.add_argument("--rtl-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    app = args.firmware.resolve() / "board-app"
    rtl = json.loads(args.rtl_receipt.read_bytes())
    if rtl["result"] != "pass" or rtl["flash_sha256"] != digest(app / "slot-a.flash"):
        raise ValueError("RTL receipt must pass with this firmware")
    ctl = ROOT / "sw/flight/loop-measurement/src"
    includes = [ctl, app, *[app / f for f in ("soc-map", "dma", "timers", "spi_host", "pinmux")]]
    exe = out / "hover-sil"
    sources = [ROOT / "sw/flight/gazebo-hil/hil.c", ctl / "control_step.c", ctl / "control_init.c"]
    subprocess.run(["gcc", "-Os", "-DGAZEBO_NATIVE_SIL", "-Wall", "-Wextra", "-Werror",
                    *["-I"+str(p) for p in includes], *sources, "-o", exe], check=True)
    samples = rtl["frames"]
    output = subprocess.run([exe], text=True, capture_output=True, check=True,
                            input="".join(" ".join(map(str,row["bmi_counts"]))+"\n" for row in samples)
                            + "quit\r\n")
    lines = output.stdout.splitlines()
    (out / "native.log").write_text(output.stdout)
    if len(lines) != 1 + len(samples) or lines[0] != "READY":
        raise ValueError("native sample count or handshake mismatch")
    for seq, (line, frame) in enumerate(zip(lines[1:], samples, strict=True)):
        fields = line.split()
        if (fields[:2] != ["PWM", str(seq)] or
                list(map(int, fields[2:])) != frame["pwm_us"]):
            raise ValueError(f"native widths differ from RTL pins at frame {seq}: {line}")
    result = dict(result="pass", native_executable=str(exe), native_sha256=digest(exe),
                  flash_sha256=rtl["flash_sha256"], rtl_receipt_sha256=digest(args.rtl_receipt),
                  frames=len(samples), widths_equal=9*len(samples))
    (out/"result.json").write_text(json.dumps(result, indent=2)+"\n")
    print(f"Native SIL: {result['widths_equal']} widths equal across {len(samples)} RTL frames")


if __name__ == "__main__":
    main()
