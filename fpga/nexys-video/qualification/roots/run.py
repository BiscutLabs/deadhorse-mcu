"""Audit the shared pin fence, clock controls, and main-release input on a routed board."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent))
from check import digest, reset_rows, rows


def expected_rows(actual):
    reset = "core/soc/resetDomains/"
    pin = reset + "pin/"
    ar = pin + "ar/second_reg/C"
    br = pin + "br/second_reg/C"
    return {
        ("aon", "main8", "CDC-1", br, pin + "ba/metastable_reg/D"),
        ("main8", "aon", "CDC-1", ar, pin + "ab/metastable_reg/D"),
        ("aon", "mmcm48", "CDC-10", br, "core/soc/clocks/dividerRelease/metastable_reg/D"),
        ("aon", "mmcm48", "CDC-10", br, "osc_enable_meta_reg/D"),
        ("aon", "main8", "CDC-10", reset + "released_consumerAon_aonConsumerRelease/release_stage_1_reg/C",
         reset + "released_warmMain_r/first_reg/D"),
    } | reset_rows(actual, {("main8", "CDC-10", pin + "ar/first_reg/CLR"),
                            ("aon", "CDC-10", pin + "br/first_reg/CLR")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("report_directory", type=Path)
    args = parser.parse_args()
    output = args.report_directory.resolve()
    output.mkdir(parents=True, exist_ok=True)
    covered = output / "covered.json"
    covered.unlink(missing_ok=True)
    checkpoint = args.checkpoint.resolve(strict=True)
    work = Path(tempfile.mkdtemp(prefix="roots-", dir=output))
    executable = shutil.which("vivado") or shutil.which("vivado.bat")
    if not executable:
        raise FileNotFoundError("Vivado is required")
    inputs = [checkpoint, HERE.parent / "check.py", HERE.parent / "sram_logic.tcl",
              *sorted(p for p in HERE.iterdir() if p.is_file())]
    hashes = {str(p): digest(p) for p in inputs}
    (work / "inputs.json").write_text(json.dumps(hashes, indent=2) + "\n")

    def job(name):
        folder = work / name
        folder.mkdir()
        command = [executable, "-mode", "batch", "-nojournal", "-nolog", "-source",
                   str(HERE / "audit.tcl"), "-tclargs", str(checkpoint), name]
        with (folder / "console.log").open("w") as log:
            subprocess.run(command, check=True, cwd=folder, stdout=log, stderr=subprocess.STDOUT)
        if not (folder / "pass.txt").is_file():
            raise ValueError(f"Incomplete {name} evidence in {folder}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(job, ["structure", *(str(i) for i in range(6))]))
    actual = rows(work / "structure" / "cdc.rpt")
    expected = expected_rows(actual)
    destinations = {r[-1] for r in expected}
    audited = {r for r in actual if r[-1] in destinations}
    if audited != expected:
        raise ValueError(f"Root CDC inventory differs: added={audited-expected}; missing={expected-audited}")
    if {str(p): digest(p) for p in inputs} != hashes:
        raise ValueError("Physical checkpoint or qualification inputs changed")
    receipt = work / "verified.json"
    receipt.write_text(json.dumps(sorted(audited), indent=2) + "\n")
    receipt.replace(covered)
    print(f"Qualified {len(audited)} routed CDC findings. Evidence in {work}")


if __name__ == "__main__":
    main()
