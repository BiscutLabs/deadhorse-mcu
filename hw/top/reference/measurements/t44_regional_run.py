"""Place a freshly assembled T44 regional chip and run its ordinary repair and CTS."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[4]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compact", action="store_true",
                        help="Use the measured site-aligned USB fence at every stage")
    for key in ("map", "chip", "geometry", "flow", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    flow, chip, mapped, geometry, output = [
        path.resolve() for path in (args.flow, args.chip, args.map, args.geometry, args.output)]
    for directory in (flow, chip, mapped, geometry, output):
        directory.relative_to(ROOT / "build")
    for tag in ("floor", "pdn", "placement", "cts"):
        if (flow / "runs" / tag).exists():
            raise FileExistsError(f"Use a fresh physical run tag: {tag}")
    output.mkdir(parents=True, exist_ok=False)
    commands = []

    def run(label, command):
        command = list(map(str, command))
        start = time.monotonic()
        with (output / (label + ".log")).open("x") as stream:
            process = subprocess.run(command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
        commands.append(dict(step=label, command=command, returncode=process.returncode,
                             seconds=time.monotonic() - start))
        (output / "commands.json").write_text(json.dumps(commands, indent=2) + "\n")
        print(label, process.returncode, commands[-1]["seconds"], flush=True)
        process.check_returncode()

    def stage(label, state, first, last):
        run(label, [sys.executable, ROOT / "tools/physical/chip.py", "--config", flow / "config.json",
                    "--state", state, "--from-step", first, "--to-step", last, "--tag", label,
                    "--output", output / label])
        final_step = sorted((flow / "runs" / label).glob("[0-9]*-*/state_out.json"))[-1]
        if not final_step.parent.name.endswith(last.lower().replace(".", "-")):
            raise ValueError(f"Unexpected final stage {final_step}")
        return final_step

    def region(label, mode, state):
        run(label, ["openroad", "-python", "-exit", Path(__file__).with_name("t44_usb_placement.py"),
                    mode, *(["--compact"] if args.compact else []),
                    "--chip", chip, "--map", mapped, "--geometry", geometry,
                    "--state", state, "--output", output / label])

    floor = stage("floor", flow / "initial-state.json", "OpenROAD.Floorplan", "Odb.CheckMacroAntennaProperties")
    run("power", ["openroad", "-python", "-exit", ROOT / "tools/physical/chip_power.py",
                  "--state", floor, "--output", output / "power"])
    pdn = stage("pdn", output / "power/state.json", "Odb.SetPowerConnections", "OpenROAD.GeneratePDN")
    region("fence", "attach", pdn)
    placed = stage("placement", output / "fence/state_out.json", "Odb.RemovePDNObstructions", "OpenROAD.GlobalPlacement")
    region("placed-group", "verify", placed)
    # The previous one-placement repair exclusion and clock-pin trial do
    # not apply to a new database. Use standard LibreLane for both stages.
    cts = stage("cts", output / "placed-group/state_out.json", "OpenROAD.RepairDesignPostGPL", "OpenROAD.CTS")
    region("cts-group", "verify", cts)
    (output / "result.json").write_text(json.dumps({
        "status": "CTS complete; timing and electrical qualification pending",
        "placement_state": str(output / "placed-group/state_out.json"),
        "cts_state": str(output / "cts-group/state_out.json"),
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
