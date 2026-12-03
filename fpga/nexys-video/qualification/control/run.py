"""Run the FPGA control-crossing audit against an immutable implemented checkpoint."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("report_directory", type=Path)
    args = parser.parse_args()
    checkpoint = args.checkpoint.resolve(strict=True)
    output = args.report_directory.resolve()
    output.mkdir(parents=True, exist_ok=True)
    covered = output / "covered.json"
    # A failed or interrupted rerun must never expose stale accepted identities.
    covered.write_text("[]\n", encoding="utf-8")
    report = Path(tempfile.mkdtemp(prefix="control-", dir=output))
    source = Path(__file__).resolve().parent
    tracked = [checkpoint, source.parent / "sram_logic.tcl", *sorted(p for p in source.iterdir() if p.is_file())]
    before = {str(p): digest(p) for p in tracked}
    (report / "inputs.json").write_text(json.dumps(before, indent=2) + "\n", encoding="utf-8")
    vivado = shutil.which("vivado.bat") or shutil.which("vivado")
    if not vivado:
        raise RuntimeError("Vivado executable unavailable")
    with (report / "vivado-console.log").open("w", encoding="utf-8") as console:
        subprocess.run([vivado, "-mode", "batch", "-source", str(source / "extract.tcl"),
                        "-tclargs", str(checkpoint), str(report)], check=True,
                       cwd=report, stdout=console, stderr=subprocess.STDOUT)
    for script, arguments in [
        ("check.py", ["--evidence", str(report / "fifo")]),
        ("pointer.py", ["--evidence", str(report / "fifo")]),
        ("negative.py", ["--evidence", str(report / "fifo")]),
        ("warm.py", [str(report / "warm"), str(checkpoint)]),
        ("review.py", ["--evidence", str(report / "fifo")]),
    ]:
        with (report / (Path(script).stem + ".log")).open("w", encoding="utf-8") as console:
            subprocess.run([sys.executable, "-B", str(source / script), *arguments], cwd=report,
                           stdout=console, stderr=subprocess.STDOUT, check=True)
    if {str(p): digest(p) for p in tracked} != before:
        raise ValueError("Checkpoint or qualification sources changed during the audit")
    rows = json.loads((report / "accepted.json").read_text(encoding="utf-8"))
    pending = report / "publish.json"
    pending.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    pending.replace(covered)
    print(f"{len(rows)} critical CDC rows verified. Evidence in {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
