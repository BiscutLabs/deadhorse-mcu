"""Run the fixed Gazebo plant checks and compare physical step sizes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import uuid
from xml.etree import ElementTree as ET


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def run(plugin_build, out):
    plugin_build = plugin_build.resolve(strict=True)
    plugin_build.relative_to(ROOT / "build")
    out = out.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    source = HERE / "stallion.sdf"
    inputs = [source, HERE / "stallion_forces.hh", HERE / "stallion_system.cc", HERE / "live_link.hh",
              HERE / "CMakeLists.txt", HERE / "check_forces.cc", HERE / "check_world.cc",
              HERE / "check_model.py", HERE / "environment.json",
              *sorted((HERE / "meshes").glob("*.obj")),
              plugin_build / "libstallion-plant.so", plugin_build / "stallion-world-check",
              plugin_build / "stallion-plant-check"]
    report = {"status": "failed", "model_class": "uncalibrated prototype",
              "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
              "commands": [], "results": {}}
    env = {**os.environ, "GZ_SIM_SYSTEM_PLUGIN_PATH": str(plugin_build),
           "GZ_SIM_RESOURCE_PATH": str(HERE), "GZ_IP": "127.0.0.1"}

    def command(name, args):
        args = list(map(str, args))
        proc = subprocess.run(args, env={**env, "GZ_PARTITION": "f02-" + uuid.uuid4().hex},
                              cwd=ROOT, text=True, capture_output=True, timeout=30)
        (out / (name + ".log")).write_text(proc.stdout + proc.stderr, encoding="utf-8")
        report["commands"].append({"name": name, "command": args, "returncode": proc.returncode})
        proc.check_returncode()
        return proc.stdout

    def world(sdf, scenario, half=False):
        tag = ("refined-" if half else "") + scenario
        text = command(tag, [plugin_build / "stallion-world-check", sdf, scenario,
                             *(["half-step"] if half else [])])
        row, = (line for line in text.splitlines() if line.startswith("scenario="))
        fields = {k: float(v) for k, v in (word.split("=") for word in row.split()[1:])}
        report["results"][tag] = fields
        return fields

    try:
        command("validate", ["gz", "sdf", "-k", source])
        command("analytical", [plugin_build / "stallion-plant-check"])
        for scenario in ("hover", "left-motor", "right-motor", "roll-positive", "roll-negative",
                         "tail-left", "tail-right", "tilt", "jammed-tilt"):
            world(source, scenario)

        # Keep the nominal model source immutable. Resolve its locally
        # authored visual meshes before writing the alternate world to build/.
        refined = ET.parse(source)
        refined.find("./world/physics/max_step_size").text = "0.0005"
        for uri in refined.findall(".//mesh/uri"):
            uri.text = str((HERE / uri.text).resolve(strict=True))
        refined_sdf = out / "half-step.sdf"
        refined.write(refined_sdf, encoding="utf-8", xml_declaration=True)
        for scenario in ("left-motor", "roll-negative"):
            coarse = report["results"][scenario]
            fine = world(refined_sdf, scenario, half=True)
            # Resolution criterion: less than one 1-ms step at 0.4 rad/s
            # or 4 rad/s² in these short pulses. See model.md.
            if abs(fine["roll_rad"] - coarse["roll_rad"]) > 0.0004:
                raise ValueError(f"{scenario}: roll angle sensitive to timestep")
            if abs(fine["gyro_x_rad_s"] - coarse["gyro_x_rad_s"]) > 0.004:
                raise ValueError(f"{scenario}: roll rate sensitive to timestep")
        report["status"] = "pass"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
        raise
    finally:
        (out / "result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin-build", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    opts = parser.parse_args()
    run(opts.plugin_build, opts.output)
