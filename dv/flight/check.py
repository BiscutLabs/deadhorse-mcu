"""Run the available F01 firmware checks. An incomplete acceptance campaign exits 2."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from io_measure import HERE, ROOT, peer_link_command
from bench.board_run import inspect_wire
from bench.stream_run import inspect_stream


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True, choices=("F01",))
    parser.add_argument("--output", required=True, type=Path, help="parent of a fresh campaign directory")
    args = parser.parse_args()
    parent = args.output.resolve()
    parent.relative_to(ROOT/"build")
    parent.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="campaign-", dir=parent))
    print(out, flush=True)
    results = dict(task="F01", status="running", checks=[], deferred_to_F08=[
        "Physical BMI270 and concurrent CRSF/GPS traffic during the recorder test",
        "Gap-free third-UART durable-media readback after flush and power-cycle"],
        remaining_firmware=["Complete armed and startup call graphs together, release alignment, "
                            "actuator skew, worst stack and reset in that image"],
        commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
    receipt = out/"result.json"

    def save():
        receipt.write_text(json.dumps(results, indent=2)+"\n")

    def command(name, cmd):
        log = out/(name+".log")
        cmd = list(map(str, cmd))
        print(name, flush=True)
        with log.open("w") as output:
            rc = subprocess.run(cmd, stdout=output, stderr=subprocess.STDOUT).returncode
        results["checks"].append(dict(name=name, command=cmd, log=log.name, returncode=rc))
        save()
        return rc == 0

    def serial_replay(profile, frames):
        name = f"serial-{profile}-{frames}"
        app_dir = out/name
        app_dir.mkdir()
        prep = [sys.executable, HERE/"bench/prepare.py", app_dir, "--rx-after-start", "--profile", profile]
        stream = frames > 6
        if stream:
            prep += ["--stream-frames", frames]
        if not command(name+"-build", prep):
            return
        app = app_dir/"board-app"
        symbols = {p[2]: p[0] for line in (app/"symbols").read_text().splitlines() if len(p := line.split()) == 3}
        expected = json.loads((app/"expected.json").read_bytes())
        wire = app_dir/"rtl.wire"
        cmd = [out/"serial-peer", app/"slot-a.flash", symbols["get_byte"], symbols["f01_fault"],
               wire, frames*(2 if profile == "float" else 1)]
        if stream:
            cmd.append("stream")
        if not command(name+"-rtl", cmd):
            return
        nonce = 0xbc438201  # sent by the independent serial peer
        try:
            if stream:
                decoded = inspect_stream(wire, expected, nonce, (app/"native-control.u32le").read_bytes())
            else:
                decoded = inspect_wire(wire.read_bytes(), expected, nonce)
            ok = decoded["control_meets_deadline"] and decoded["spi_upper_bound_meets_deadline"]
        except (OSError, ValueError) as error:
            ok, decoded = False, {"error": str(error)}
        decoded["target"] = "production RTL"
        report = app_dir/"receipt.json"
        report.write_text(json.dumps(decoded, indent=2)+"\n")
        results["checks"].append(dict(name=name+"-receipt", log=str(report.relative_to(out)),
                                      returncode=0 if ok else 1))
        save()

    python = [sys.executable, "-B"]
    model, watcher = out/"loaded", out/"lite"
    try:
        command("host-tests", python+["-m", "unittest", "discover", "-s", HERE/"bench", "-p", "test_*.py"])
        command("startup", python+[HERE/"startup_measure.py", "--output", out/"startup"])
        lite_ok = command("lite-watcher", python+[ROOT/"sw/lite/watcher/measure.py", "--routed", "--output", watcher])
        rtl_ok = command("loaded-rtl", python+[HERE/"io_measure.py", "--output", model, "--rx-after-start",
                                               "--control-frames", 128, "--negative-controls"])
        if rtl_ok:
            command("integrated", python+[HERE/"integrated_measure.py", "--model", model,
                                         "--output", out/"integrated", "--slow-reserve", "--startup-faults",
                                         "--fixed-fallback"])
            if (out/"integrated/result.json").is_file():
                command("integrated-slot-recovery", python+[HERE/"slot_recovery.py", "--model", model,
                        "--integrated", out/"integrated", "--output", out/"slot-recovery"])
            command("cold-access", python+[HERE/"xip_measure.py", "--model", model, "--output", out/"xip"])
            if lite_ok:
                command("paired-slots", python+[HERE/"paired_measure.py", "--model", model, "--watcher", watcher,
                                                "--output", out/"paired"])
            if command("serial-peer-link", peer_link_command(model, HERE/"bench/serial_peer.cpp", out/"serial-peer")):
                for profile, frames in (("fixed", 6), ("float", 6), ("fixed", 128)):
                    serial_replay(profile, frames)
        results["status"] = "failed" if any(c["returncode"] for c in results["checks"]) else "incomplete"
    except Exception as error:
        results.update(status="failed", error=str(error))
        raise
    finally:
        save()
    print(f"{results['status']}: {receipt}", flush=True)
    return 1 if results["status"] == "failed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
