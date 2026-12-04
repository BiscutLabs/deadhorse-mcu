"""Run or replay the Gazebo / Deadhorse peripheral-boundary experiment."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time

from board_link import BoardLink, bmi_counts
from audit_capture import check as audit
from rtl_link import RtlLink, SilLink
from runtime import BUILD, GZ, HERE, IMAGE, ROOT, Runtime

TRIM = [1350, 1350, 1280, 1000, 2000, 1500, 1500, 1500, 1500]
KICK_FRAME = 100
DEFAULT_STEPS = 2000


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def simulator_sources():
    names = ("stallion.sdf", "stallion_system.cc", "stallion_forces.hh", "live_link.hh", "CMakeLists.txt",
             "check_forces.cc", "check_world.cc", "host/CMakeLists.txt", "host/world_client.cc",
             "transition_demo.py", "gui.config", "plot_trace.py", "environment.json")
    paths = [HERE / name for name in names] + sorted((HERE / "meshes").glob("*.obj"))
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}


def program(bit, folder, *, realtime=False, reloadable_release=None):
    bit = bit.resolve(strict=True)
    bit.relative_to(BUILD)
    qualification = json.loads((bit.parent / "gazebo-hil.json").read_bytes())
    if (qualification["schema"]!=1 or qualification["main_sram_bytes"]!=32768 or
            qualification["bitstream_sha256"]!=digest(bit)):
        raise ValueError("FPGA image does not match the qualified Gazebo peripheral fixture and firmware")
    if reloadable_release is not None:
        from firmware_upload import PROFILE
        if qualification["profile"]!=PROFILE or qualification!=json.loads(reloadable_release.read_bytes()):
            raise ValueError("reloadable qualification differs from the requested FPGA configuration")
    else:
        fw = bit.parent / "board-app"
        expected = json.loads((fw / "expected.json").read_bytes())
        fixture_profile = "gazebo-stream-bmi270-crsf-pwm9" if realtime else "gazebo-bmi270-pwm9"
        software_profile = "gazebo-realtime-crsf500" if realtime else "gazebo-hover-stepped"
        if (qualification["profile"]!=fixture_profile or expected["profile"]!=software_profile or
                expected["sha256"]!=digest(fw/"slot-a.flash") or
                qualification["firmware_flash_sha256"]!=expected["sha256"]):
            raise ValueError("fixed bench firmware or peripheral fixture differs from its qualification")
    with (folder / "jtag.log").open("w") as log:
        tool = shutil.which("vivado") or shutil.which("vivado.bat")
        if not tool:
            raise RuntimeError("Vivado is required to bind this run to a fresh board image")
        subprocess.run([tool, "-mode", "batch", "-source", ROOT / "fpga/nexys-video/bringup/program.tcl",
                        "-tclargs", bit], cwd=folder, stdout=log, stderr=subprocess.STDOUT, check=True)
    return dict(bit_sha256=digest(bit), qualification=qualification,
                release=json.loads(bit.with_suffix(".bit.json").read_bytes()))


def assess(rows, target, impulse, swapped=False):
    if len(rows) < KICK_FRAME + 101:
        raise ValueError("scenario ended before the post-disturbance observation window")
    start = rows[KICK_FRAME]["before"]["roll_deg"]
    post = rows[KICK_FRAME+1:]
    rates = [row["before"]["gyro"][0] for row in post]
    rolls = [row["after"]["roll_deg"] - start for row in post]
    peak = max(abs(roll) for roll in rolls)
    sign = math.copysign(1, impulse)
    # Left motor is on +Y in body FLU. Raising its thrust gives +roll torque.
    # The independent oracle is airframe geometry, not the firmware mixer.
    applied = [row["applied_pwm_us"] for row in post[:100]]
    opposing = sum(sign * (p[0] - p[1]) < 0 for p in applied)
    peak_rate = max(rates[:30], key=abs)
    terminal_rate = sum(abs(rate) for rate in rates[-30:])/len(rates[-30:])
    metrics = dict(peak_roll_deg=peak, final_roll_deg=rolls[-1],
                   initial_peak_rate_rad_s=peak_rate, terminal_rate_rad_s=terminal_rate,
                   opposing_roll_frames_first_100=opposing,
                   final_altitude_m=post[-1]["after"]["position"][2])
    checks = dict(impulse_direction=sign*peak_rate > 0.02)
    if target != "plant":
        checks.update(restoring_motor_command=opposing > 50,
                      roll_recovers=abs(rolls[-1]) <= max(0.5, 0.35*peak) and terminal_rate < 0.1)
    return dict(metrics=metrics, checks=checks, passed=all(checks.values()))


def run(args):
    out = args.output.resolve()
    out.relative_to(BUILD)
    out.mkdir(parents=True, exist_ok=False)
    rt = Runtime(out, not args.headless)
    report = dict(status="failed", target=args.target, impulse_Nms=args.impulse,
                  scenario=args.scenario,
                  image=IMAGE, model_sha256=digest(HERE / "stallion.sdf"),
                  source_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                  steps_requested=args.steps, time_mode="externally stepped, 1 ms simulation/sample",
                  actuator_wiring="swap front motors" if args.swap_front else "normal")
    journal = out / "trace.jsonl"
    source_dirs = (HERE, ROOT / "sw/flight/gazebo-hil")
    expected_simulator = simulator_sources()
    report["sources"] = {p.relative_to(ROOT).as_posix(): digest(p)
                         for parent in source_dirs for p in sorted(parent.rglob("*"))
                         if p.is_file() and "__pycache__" not in p.parts}
    start = time.monotonic()
    try:
        with ExitStack() as stack:
            stack.callback(rt.close)
            rt.start()
            rt.build()
            if simulator_sources() != expected_simulator:
                raise RuntimeError("Simulator inputs changed during compilation")
            report["compiled_simulator_sha256"] = {
                name: digest(out / name) for name in ("plugin/libstallion-plant.so", "client/world_client")
            }
            rt.execute("ctest", "--test-dir", rt.output + "/plugin", "--output-on-failure")
            rt.launch()
            rt.connect()
            state = rt.step("start", TRIM, 0)
            initial_stamp = state["sim_ns"]
            pilot = None
            if args.scenario == "transition":
                from transition_demo import TransitionPilot, assess_transition
                pilot = TransitionPilot()
                report.update(command_source="external scripted pilot, plant demonstration",
                              time_mode="10 ms pilot updates, 1 ms Gazebo integration")
                if not args.headless:
                    rt.follow()
            link = None
            if args.target == "fpga":
                report.update(program(args.bitstream, out))
                # The original ROM cold-loads the application from bench flash.
                log = stack.enter_context((out / "uart.wire").open("xb"))
                link = BoardLink(args.port, log)
                stack.callback(link.close)
                link.start()
            elif args.target == "sil":
                link = SilLink(args.sil_peer, out)
                stack.callback(link.close)
                link.start()
                report["sil_sha256"] = link.proof["sha256"]
            elif args.target == "rtl":
                link = RtlLink(args.rtl_receipt, out)
                stack.callback(link.close)
                link.start()
                report.update(flash_sha256=link.proof["flash_sha256"],
                              rtl_peer_sha256=link.proof["pin_peer_sha256"])
            rows = []
            with journal.open("x", encoding="utf-8", buffering=1) as trace:
                for index in range(args.steps):
                    counts = bmi_counts(state["accel"], state["gyro"])
                    observed = link.sample(index+1, counts) if link else None
                    measured = observed["width_us"] if observed else TRIM
                    applied = list(measured)
                    phase = None
                    if pilot:
                        applied, phase = pilot.command((state["sim_ns"] - initial_stamp) / 1e9, state)
                    if args.swap_front:
                        applied[0], applied[1] = applied[1], applied[0]
                    kick = args.impulse if index == KICK_FRAME and not pilot else 0
                    after = rt.step("step10" if pilot else "step", applied, kick)
                    if after["sim_ns"] - state["sim_ns"] != (10 if pilot else 1)*1000000:
                        raise ValueError("missed Gazebo simulation tick")
                    row = dict(frame=index, before=state, imu_counts=counts, board=observed,
                               applied_pwm_us=applied, impulse_Nms=kick, after=after)
                    if phase:
                        row["transition"] = phase
                        if not args.headless and index in (50, 1000, 1400, 2100):
                            folder = f"view-{index:04}"
                            rt.verify_view(after["position"])
                            report.setdefault("stage_views", []).append(
                                dict(time_s=index / 100, stage=phase["stage"], file=folder + "/" + rt.snapshot(folder)))
                    trace.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
                    rows.append(row)
                    state = after
            if pilot:
                report.update(assess_transition(rows))
            elif args.prefix:
                report.update(scope="pin transport prefix", passed=True)
            else:
                report.update(assess(rows, args.target, args.impulse))
            report.update(steps=len(rows), elapsed_sim_s=(state["sim_ns"]-rows[0]["before"]["sim_ns"])*1e-9)
            if args.check_input_loss:
                report["input_loss"] = link.check_input_loss(rows[-1]["board"], len(rows)+1)
            if not args.headless:
                report["screenshot"] = "view/" + rt.snapshot()
            rt.execute("python3", GZ + "/plot_trace.py", rt.output)
            if not report["passed"]:
                raise ValueError("dynamic acceptance failed; see checks and trace")
            report["status"] = "passed"
    except Exception as exc:
        report["status"] = "failed"
        report["error"] = str(exc)
        print(exc, file=sys.stderr)
    finally:
        report["elapsed_wall_s"] = time.monotonic()-start
        if journal.exists():
            report["trace_sha256"] = digest(journal)
        if (out / "uart.wire").is_file():
            report["wire_sha256"] = digest(out / "uart.wire")
        if "steps" in report:
            try:
                if simulator_sources() != expected_simulator:
                    raise ValueError("Simulator inputs changed during the episode")
                report["audit"] = audit(out, report)
            except Exception as exc:
                report.update(status="failed", error=f"Capture audit failed: {exc}")
        (out / "result.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("status", "target", "steps", "metrics", "checks", "audit", "error")
                      if k in report}, indent=2))
    print(out / "result.json")
    return int(report["status"] != "passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    capture = sub.add_parser("run")
    capture.add_argument("--target", required=True, choices=("plant", "sil", "rtl", "fpga"))
    capture.add_argument("--sil-peer", type=Path, help="native hover-sil executable under build/")
    capture.add_argument("--rtl-receipt", type=Path, help="result.json from rtl_check.py")
    capture.add_argument("--prefix", action="store_true", help="short transport capture without maneuver scoring")
    capture.add_argument("--port", default="COM3")
    capture.add_argument("--bitstream", type=Path)
    capture.add_argument("--output", type=Path, required=True, help="fresh directory inside build/")
    capture.add_argument("--steps", type=int, help="number of sensor frames or transition pilot updates")
    capture.add_argument("--scenario", choices=("hover", "transition"), default="hover")
    capture.add_argument("--impulse", type=float, default=.06, help="signed body-X impulse in N m s")
    capture.add_argument("--swap-front", action="store_true", help="intentional negative control")
    capture.add_argument("--headless", action="store_true")
    capture.add_argument("--check-input-loss", action="store_true",
                         help="withhold samples after the FPGA episode, verify all nine pins disable and stay disabled")
    replay = sub.add_parser("replay")
    replay.add_argument("capture", type=Path)
    replay.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "run":
        if args.scenario == "transition" and (args.target != "plant" or args.swap_front or args.prefix):
            parser.error("The scripted transition visualization uses the plant target and normal actuator wiring")
        if args.check_input_loss and args.target != "fpga":
            parser.error("--check-input-loss measures the physical FPGA output enables")
        if args.steps is None:
            args.steps = 2400 if args.scenario == "transition" else DEFAULT_STEPS
        if args.target == "fpga" and not args.bitstream:
            parser.error("FPGA runs require a qualified external-peripheral bench bitstream")
        if args.target == "rtl" and not args.rtl_receipt:
            parser.error("RTL runs require a passing pin-peer receipt")
        if args.target == "sil" and not args.sil_peer:
            parser.error("SIL runs require the native hover-sil executable")
        if args.steps < (1 if args.prefix else KICK_FRAME + 101) or not math.isfinite(args.impulse) or args.impulse == 0:
            parser.error("need at least 201 steps and a finite nonzero disturbance")
        return run(args)
    recording = args.capture.resolve(strict=True) / "recording"
    recording.relative_to(BUILD)
    if not (recording / "state.tlog").is_file():
        parser.error("capture has no Gazebo state log")
    out = args.output.resolve()
    out.relative_to(BUILD)
    out.mkdir(parents=True, exist_ok=False)
    rt = Runtime(out, True)
    try:
        rt.start()
        rt.launch(playback=recording)
        meta = json.loads((args.capture / "result.json").read_bytes())
        if meta.get("scenario") == "transition":
            rt.follow()
        return rt.viewer.wait()
    finally:
        rt.close()


if __name__ == "__main__":
    sys.exit(main())
