"""Drive the native RT500 firmware with historical Gazebo IMU and scripted CRSF."""
import argparse
from collections import deque
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from board_link import bmi_counts
from capture_writer import CaptureWriter
from live_plant import LivePlant, PORT
from pilot_motion import PilotMotion
from receiver import scripted_pilot
from rtl_link import ControllerProcess
from runtime import BUILD, GZ, HERE, IMAGE, ROOT, inside

DT_NS = 2_000_000
TICKS = 5000


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def capture(folder, receipt, gui, history_samples):
    proof = json.loads(receipt.read_bytes())
    exe = receipt.parent/"rt-sil"
    if proof.get("status") != "passed" or sha(exe) != proof["native_sha256"]:
        raise ValueError("Expected a passing RT500 SIL receipt matching its native executable")
    plant=LivePlant(folder,gui)
    try:
        plant.start_server(publish_port=False)
        cmd=["docker","exec",plant.runtime.name,"/ros_entrypoint.sh","python3","-B",
             GZ+"/check_pilot_sil.py","--guest",inside(folder),inside(receipt),
             str(plant.token),str(history_samples)]
        # Two flushed guest markers bracket the control measurements on the physical host
        # wall clock without putting a Docker pipe round trip on each 2 ms control tick.
        markers={}
        with subprocess.Popen(cmd,stdout=subprocess.PIPE,text=True) as proc:
            for line in proc.stdout:
                stamp=time.perf_counter_ns()
                marker=line.strip()
                if marker not in ("FIRST","LAST") or marker in markers:
                    raise RuntimeError("Unexpected guest control timing marker")
                markers[marker]=stamp
            if proc.wait() or list(markers)!=["FIRST","LAST"]:
                raise RuntimeError("Incomplete native controller run or timing markers")
        (folder/"host-clock.json").write_text(json.dumps(markers)+"\n")
    finally:
        plant.close()


def guest(folder,receipt,token,history_samples):
    # Keep synchronous controller requests and native sensor data in the same pinned guest.
    # The Windows/FPGA runner continues to exercise the distinct physical host path.
    proof=json.loads(receipt.read_bytes())
    exe=receipt.parent/"rt-sil"
    if sha(exe)!=proof["native_sha256"]:
        raise ValueError("Pinned guest executable differs from native build receipt")
    with ExitStack() as stack:
        ctl=ControllerProcess([str(exe)],folder,"rt-controller",proof,local=True)
        stack.callback(ctl.close)
        ctl.start()
        plant=LivePlant(folder,False)
        plant.token=token
        plant.connect(PORT)
        stack.callback(plant.sock.close)
        log = stack.enter_context(CaptureWriter(folder/"events.jsonl"))
        def save(**values):
            log.write(json.dumps(values, separators=(",",":"), allow_nan=False)+"\n")
        q = deque()
        for _ in range(history_samples):
            observed = plant.recv(timeout=.5)
            q.append(observed)
            save(kind="history", state=observed)
        for tick in range(TICKS):
            observed = plant.recv(timeout=.5)
            if tick==0 or tick==TICKS-1:
                print("FIRST" if tick==0 else "LAST",flush=True)
            sensor = q.popleft()
            q.append(observed)
            axes = bmi_counts(sensor["accel"], sensor["gyro"])
            phase, pilot = scripted_pilot(tick*.002)
            packet = pilot.frame() if pilot is not None and tick%10==0 else b""
            frame, *widths = ctl.fields((*axes, packet.hex() or "-"))
            if frame != tick or len(widths)!=9 or (any(widths) and not all(1000<=w<=2000 for w in widths)):
                raise ValueError(f"Invalid native control frame {frame} at tick {tick}")
            applied_id = 0
            if tick%2==0:
                applied_id = tick//2+1
                plant.pwm(applied_id,widths)
            save(kind="control", tick=tick, phase=phase, sensor_seq=sensor["seq"],
                 axes=axes, crsf_hex=packet.hex(), channels=list(pilot.channels()) if packet else [],
                 width_us=widths, sent_pwm_seq=applied_id, state=observed)


def inspect(folder, history_samples=10):
    history = deque()
    widths_by_id = {}
    echo_counts = stale_states = 0
    next_tick = 0
    first = last = previous = None
    first_enabled = cutoff = last_rc = None
    reconnect = []
    motion = PilotMotion()
    max_rise = 0.
    def require(test, message):
        if not test: raise ValueError(message)
    with (folder/"events.jsonl").open() as rows:
        for line in rows:
            row = json.loads(line)
            state = row["state"]
            if previous is not None:
                require(state["seq"]==previous["seq"]+1 and state["sim_ns"]-previous["sim_ns"]==DT_NS,
                        "Missing or reordered native simulation state")
            previous = state
            if row["kind"]=="history":
                require(next_tick==0 and len(history)<history_samples, "Unexpected prefill sample")
                history.append(state)
                continue
            tick = next_tick
            require(row["kind"]=="control" and row["tick"]==tick and len(history)==history_samples,
                    "Native controller omitted a tick or prefill")
            next_tick += 1
            sensor = history.popleft()
            history.append(state)
            require(state["sim_ns"]-sensor["sim_ns"]==DT_NS*history_samples and row["sensor_seq"]==sensor["seq"]
                    and row["axes"]==list(bmi_counts(sensor["accel"],sensor["gyro"])),
                    "Controller received a non-historical or mismatched IMU measurement")
            t = tick*.002
            phase, pilot = scripted_pilot(t)
            packet = pilot.frame() if tick%10==0 and pilot else b""
            require(phase==row["phase"] and row["crsf_hex"]==packet.hex()
                    and row["channels"]==(list(pilot.channels()) if packet else []),
                    "Recorded script or CRSF payload changed")
            applied = state["applied_pwm_seq"]
            if applied:
                require(applied in widths_by_id and state["pwm_us"]==widths_by_id[applied] and
                        bool(state["output_enabled"])==any(state["pwm_us"]), "Unexpected Gazebo actuator input")
                echo_counts += 1
            else:
                require(not any(state["pwm_us"]), "Unidentified nonzero actuator input")
                if t>.2: stale_states += 1
            frame_id = row["sent_pwm_seq"]
            require(frame_id==(tick//2+1 if tick%2==0 else 0), "Wrong actuator application cadence")
            if frame_id:
                widths = row["width_us"]
                widths_by_id[frame_id] = widths
                if any(widths) and first_enabled is None: first_enabled=t
                if t>=7 and first_enabled is not None and not any(widths) and cutoff is None: cutoff=tick
                if 8.2<=t<=8.9: reconnect.append(not any(widths))
            if packet and t<7: last_rc=tick
            if first is None: first=state
            last=state
            max_rise=max(max_rise, state["position"][2]-first["position"][2])
            motion.observe(t,state)
    require(next_tick==TICKS and first and last, "Incomplete native control trace")
    clock_file=folder/"host-clock.json"
    if clock_file.is_file():
        clock=json.loads(clock_file.read_bytes())
        elapsed_ns=clock["LAST"]-clock["FIRST"]
    else:
        # Older captures were received and timestamped directly on Windows.
        elapsed_ns=last["arrival_ns"]-first["arrival_ns"]
    factor=(last["sim_ns"]-first["sim_ns"])/elapsed_ns
    cutoff_us=None if last_rc is None or cutoff is None else (cutoff-last_rc)*DT_NS//1000
    checks=dict(realtime=.98<=factor<=1.02, actuator_echo=echo_counts>=.98*TICKS and not stale_states,
                explicit_arm=first_enabled is not None and 1<=first_enabled<1.5,
                takeoff=max_rise>.02, receiver_loss=cutoff_us is not None and 100_000<=cutoff_us<=120_000,
                reconnect_disarmed=bool(reconnect) and all(reconnect), **motion.directions())
    return dict(checks=checks, median_body_rates_rad_s=motion.medians(motion.body),
                median_world_rates_rad_s=motion.medians(motion.world), realtime_factor=factor,
                controller_steps=next_tick,distinct_pwm_submissions=len(widths_by_id),echoed_states=echo_counts,
                peak_rise_m=max_rise,first_armed_s=first_enabled,receiver_loss_cutoff_us=cutoff_us)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--sil-receipt", type=Path, required=True)
    args.add_argument("--output", type=Path, required=True)
    args.add_argument("--gui", action="store_true")
    args.add_argument("--history-samples", type=int, choices=(10,14), default=10,
                      help="select the 20 ms flight profile or 28 ms transport stress profile")
    opt = args.parse_args()
    receipt = opt.sil_receipt.resolve(strict=True)
    receipt.relative_to(BUILD)
    folder = opt.output.resolve()
    folder.relative_to(BUILD)
    folder.mkdir(parents=True, exist_ok=False)
    proof = json.loads(receipt.read_bytes())
    report = dict(status="failed", scope="Native controller and live Gazebo; digital IMU and CRSF at the native application interface.",
                  command=sys.argv,receipt=str(receipt.relative_to(ROOT)),receipt_sha256=sha(receipt),
                  native_sha256=proof["native_sha256"],firmware_flash_sha256=proof["real_flash_sha256"],
                  commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),image=IMAGE,
                  source_sha256={p.name:sha(p) for p in [HERE/n for n in
                    ("check_pilot_sil.py","pilot_motion.py","receiver.py","live_plant.py","stallion_system.cc",
                     "live_link.hh","stallion.sdf","stallion_forces.hh","rtl_link.py","board_link.py")]})
    try:
        report["history_samples"]=opt.history_samples
        capture(folder,receipt,opt.gui,opt.history_samples)
        report.update(inspect(folder,opt.history_samples))
        if all(report["checks"].values()): report["status"]="passed"
    except Exception as exc:
        report["error"]=f"{type(exc).__name__}: {exc}"
    finally:
        if (folder/"events.jsonl").is_file(): report["events_sha256"]=sha(folder/"events.jsonl")
        if (folder/"host-clock.json").is_file(): report["host_clock_sha256"]=sha(folder/"host-clock.json")
        (folder/"result.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps({k:report[k] for k in ("status","error","checks","median_body_rates_rad_s") if k in report},indent=2))
    return 0 if report["status"]=="passed" else 1


if __name__=="__main__":
    if sys.argv[1:2]==["--guest"]:
        guest(Path(sys.argv[2]),Path(sys.argv[3]),int(sys.argv[4]),int(sys.argv[5]))
        raise SystemExit(0)
    raise SystemExit(main())
