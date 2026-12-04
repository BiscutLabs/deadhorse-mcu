"""Qualify mirrored FPGA hover maneuvers and reject a crossed pair of motors."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from runtime import BUILD, HERE, ROOT, inside


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bitstream", type=Path, required=True)
    parser.add_argument("--sil-receipt", type=Path, required=True)
    parser.add_argument("--port", default="COM3")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(BUILD)
    out.mkdir(exist_ok=False, parents=True)
    receipt = dict(status="failed", cases=[])
    try:
        for name, impulse in (("positive", ".06"), ("negative", "-.06"), ("swapped", ".06")):
            folder = out / name
            command = [sys.executable, "-B", str(HERE / "run.py"), "run", "--target", "fpga",
                       "--bitstream", str(args.bitstream), "--port", args.port, "--impulse", impulse,
                       "--output", str(folder)]
            if args.headless or name != "positive":
                command.append("--headless")
            if name == "swapped":
                command.append("--swap-front")
            elif name == "positive":
                command.append("--check-input-loss")
            with (out / (name + ".log")).open("w") as log:
                proc = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
            result = json.loads((folder / "result.json").read_bytes())
            case = dict(name=name, exit_code=proc.returncode, checks=result.get("checks", {}),
                        status=result["status"])
            receipt["cases"].append(case)
            if name == "swapped":
                if not (proc.returncode == 1 and result.get("audit") and
                        result.get("error") == "dynamic acceptance failed; see checks and trace" and
                        case["checks"].get("impulse_direction") is True and
                        case["checks"].get("restoring_motor_command") is False):
                    raise ValueError("crossed motors did not fail the independent restoring-direction check")
            elif proc.returncode != 0 or result["status"] != "passed":
                raise RuntimeError(f"{name} hardware episode failed: {result.get('error')}")
            comparison = folder / "native-comparison.json"
            pinned = [sys.executable, str(ROOT / "tools/env/run.py"), "run", "--", "python3", "-B",
                      "dv/flight/gazebo/compare_trace.py", "--capture", inside(folder), "--sil-receipt",
                      inside(args.sil_receipt.resolve(strict=True)), "--output", inside(comparison)]
            with (folder / "compare.log").open("w") as log:
                subprocess.run(pinned, cwd=ROOT, check=True, stdout=log, stderr=subprocess.STDOUT)
            case["compared_widths"] = json.loads(comparison.read_bytes())["compared_widths"]
            print(f"{name}: {case['checks']}, {case['compared_widths']} widths verified", flush=True)
        receipt["status"] = "passed"
    except Exception as exc:
        receipt["error"] = str(exc)
        print(exc, file=sys.stderr)
    finally:
        (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return int(receipt["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
