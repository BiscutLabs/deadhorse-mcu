"""Compare the locked north-site pad geometries and candidate receiver timing views."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tools/timing"))
from usb_boundary import groups, table_range


def bond_geometry(text, pin):
    body = text.split(f"  PIN {pin}\n", 1)[1].split(f"  END {pin}", 1)[0]
    landing = re.findall(r"LAYER Metal5\s*;\s*RECT ([\d. ]+) ;", body)
    if len(landing) != 1:
        raise ValueError(f"Ambiguous bond landing for {pin}")
    return {key: re.search(rf"^  {key} (.+?) ;$", text, re.M)[1]
            for key in ("ORIGIN", "SIZE", "SYMMETRY", "SITE")} | {"metal5_rect_um": landing[0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    out = (ROOT / args.output).resolve()
    out.relative_to(ROOT / "build")
    lock = json.loads((HERE / "pdk-lock.json").read_bytes())
    archive = ROOT / "build/t43/pdk-candidate/gf180mcu_fd_io.tar.zst"
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != lock["archives"][archive.name]["sha256"]:
        raise ValueError("Unexpected IO archive")

    def view(kind, filename):
        path = f"gf180mcuD/libs.ref/gf180mcu_fd_io/{kind}/{filename}"
        return subprocess.check_output(["tar", "--zstd", "-xOf", archive, path]).decode()

    cells = ("gf180mcu_fd_io__asig_5p0", "gf180mcu_fd_io__in_s", "gf180mcu_fd_io__in_c")
    geometries = {name: bond_geometry(view("lef", name + ".lef"), pin)
                  for name, pin in zip(cells, ("ASIG5V", "PAD", "PAD"))}
    if any(g != geometries[cells[0]] for g in geometries.values()):
        raise ValueError("Receiver footprint or bond landing differs")
    delays = {}
    for corner in ("ss_125C_2v97", "tt_025C_3v30", "ff_n40C_3v63", "ff_125C_3v63"):
        lib = re.sub(r"\\\r?\n", " ", view("lib", f"gf180mcu_fd_io__{corner}.lib"))
        if not re.search(r'time_unit\s*:\s*"1ns"', lib) or not re.search(
                r'capacitive_load_unit\s*\(\s*1(?:\.0+)?\s*,\s*"pf"\s*\)', lib, re.I):
            raise ValueError("Unexpected time or capacitance units")
        contents = dict(groups(lib, "cell"))
        delays[corner] = {}
        for name in cells[1:]:
            pin = dict(groups(contents[name], "pin"))["Y"]
            arc, = [arc for _, arc in groups(pin, "timing")
                    if re.search(r'related_pin\s*:\s*"PAD"', arc)
                    and re.search(r'timing_sense\s*:\s*"?(?:positive_unate)\b', arc)]
            values = {}
            for transition in ("cell_rise", "cell_fall"):
                (_, table), = groups(arc, transition)
                values[transition] = table_range(table, (0.08, 1.0), (0.0, 0.5))
            delays[corner][name] = values
    out.mkdir(parents=True, exist_ok=False)
    report = dict(pdk_revision=lock["revision"], archive_sha256=digest,
                  geometry=geometries, receiver_delay_range_ns=delays,
                  input_transition_ns=[0.08, 1.0], output_load_pf=[0, 0.5],
                  scope="Liberty rectangular sweep and LEF bond geometry. Placed waveform and board behaviour require separate checks.")
    (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Matched bond landings and PAD-to-Y timing tables at all four IO corners")


if __name__ == "__main__":
    main()
