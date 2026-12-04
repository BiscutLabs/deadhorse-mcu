"""Independent physical SRAM qualification. Execute against an immutable routed checkpoint."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument("checkpoint", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("--workers", type=int, default=2)
parser.add_argument("--main-sram-kib", type=int, choices=(16, 32), default=16)
args = parser.parse_args()
source = Path(__file__).resolve().parent
dcp = args.checkpoint.resolve(strict=True)
out = args.output.resolve()
out.mkdir(parents=True, exist_ok=True)
vivado = shutil.which("vivado")
if not vivado:
    raise SystemExit("Vivado not available")
def fingerprint(path):
    with path.open("rb") as stream:
        digest = sha256()
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
        return digest.hexdigest()

files = [dcp, *(source / name for name in (
    "sram_qualify.py", "sram_mode.tcl", "sram_logic.tcl", "sram_pulse.tcl",
    "sram_external.tcl",
))]
before = {str(path): fingerprint(path) for path in files}
(out / "inputs.json").write_text(json.dumps(before, indent=2) + "\n")
(out / "checkpoint.sha256").write_text(before[str(dcp)] + "  " + str(dcp) + "\n")
(out / "summary.txt").write_text("Qualification in progress\n")

def run(task):
    mode, phase = task
    label = f"{mode}-{phase}"
    work = out / label
    work.mkdir(exist_ok=True)
    script = {"pulse": "sram_pulse.tcl", "external": "sram_external.tcl"}.get(mode, "sram_mode.tcl")
    cmd = [vivado, "-mode", "batch", "-source", str(source / script),
           "-tclargs", str(dcp), mode, str(phase)]
    if script == "sram_mode.tcl":
        cmd.append(str(args.main_sram_kib))
    with (work / "host.log").open("w") as stream:
        start = subprocess.run(cmd, cwd=work, stdout=stream, stderr=subprocess.STDOUT)
    log = (work / "host.log").read_text(errors="replace").splitlines()
    lines = [line for line in log if line.startswith(("FAIL ", "PASS ", "ERROR:", "CHECK ", "HOLD ", "SETUP ", "DOMINATES ", "CAUSE_DOMINATES ", "TRANSFER ", "TRANSFER_DOMINATES ", "PULSE ", "PACKAGE_PULSE "))]
    passed = start.returncode == 0 and f"PASS {mode} phase={phase}" in lines
    return label, passed, lines

# Run independent modes even when another fails, preserving actionable physical evidence.
tasks = [("structure", 0), ("ordinary", 0), ("bist", 0), ("transfer", 0), ("ordinary", 4), ("transfer", 4), ("pulse", 0), ("external", 0), *(("hold", p) for p in range(6))]
result = []
with ThreadPoolExecutor(max_workers=args.workers) as pool:
    for label, ok, lines in pool.map(run, tasks):
        print(f"{label}: {'PASS' if ok else 'FAIL'}", flush=True)
        result.append((ok, f"[{label}]\n" + "\n".join(lines)))
if any(before[str(path)] != fingerprint(path) for path in files):
    result.append((False, "FAIL qualification inputs changed during execution"))
(out / "summary.txt").write_text("\n\n".join(part for _, part in result) + "\n")
raise SystemExit(0 if all(ok for ok, _ in result) else 1)
