"""Run the assisted native firmware against independent 500 Hz Gazebo dynamics."""
import argparse
from bisect import bisect_left
from collections import deque, namedtuple
from contextlib import ExitStack
import hashlib
import json
import math
from pathlib import Path
import subprocess

from assisted_audit import trajectory, yaw_of
from assisted_pilot import AssistedRadio, REVERSALS, VTOL
from assisted_incident import IncidentRadio
from board_link import bmi_counts
from capture_writer import CaptureWriter
from check_native_gnss import score as check_gnss
from incident_audit import reversal_motion
from live_plant import LivePlant, PORT
from rtl_link import ControllerProcess
from realtime_audit import rc_channels
from runtime import BUILD, HERE, inside


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect(folder, executable, token, incident=None, reversals=False, history_samples=10, radio_history=0,
            vtol=False, receiver=None):
    if receiver is None:
        if incident:
            receiver = IncidentRadio.from_capture(incident)
        elif vtol:
            receiver = AssistedRadio(scenario=VTOL, vtol=True)
        else:
            receiver = AssistedRadio(scenario=REVERSALS) if reversals else AssistedRadio()
    with ExitStack() as stack:
        controller = ControllerProcess([str(executable)],folder,"rt-controller",{},local=True)
        stack.callback(controller.close)
        controller.start()
        plant = LivePlant(folder, gui=False, navigation=True)
        plant.token = token
        plant.connect(PORT)
        stack.callback(plant.sock.close)
        log = stack.enter_context(CaptureWriter(folder/"events.jsonl"))
        history = deque(plant.recv() for _ in range(history_samples))
        previous, phase, finish = history[-1]["seq"], None, None
        limit = round(receiver.duration_s/.002)+1 if incident else 43_000
        for tick in range(limit):
            state = plant.recv(.5)
            if state["seq"] != previous+1:
                raise ValueError("missing native Gazebo state")
            previous = state["seq"]
            sample = history.popleft()
            history.append(state)
            axes = bmi_counts(sample["accel"], sample["gyro"])
            frame = b""
            radio_due = tick*.002 >= receiver.next_due_s if incident else tick%10==0
            if radio_due:
                receiver_state = history[-1-radio_history]
                label, demand = receiver.sample_pilot(tick*.002, receiver_state)
                frame = demand.frame() if demand else b""
                if label != phase:
                    phase = label
                    print(f"{tick*.002:.3f} {phase} ENU(m)={state['position']}", flush=True)
                    if not incident and phase == "disarm-final":
                        finish = tick+250
            index, *widths = controller.fields((*axes, frame.hex() or "-"))
            if index != tick or len(widths) != 9:
                raise ValueError("incomplete native controller output")
            if tick % 2 == 0:
                plant.pwm(tick//2+1, widths)
            record = dict(sim_ns=state["sim_ns"], seq=state["seq"], phase=phase,
                          position=state["position"], linear_velocity=state["linear_velocity"],
                          q=state["quaternion_wxyz"], press_ns=state["pressure_sim_ns"], pa=state["pressure_pa"],
                          imu_sim_ns=sample["sim_ns"], imu=axes, radio=frame.hex(), pwm=widths,
                          applied=state["pwm_us"], applied_seq=state["applied_pwm_seq"],
                          oe=state["output_enabled"], stale=state["link_stale"])
            record.update({k:v for k,v in state.items() if k.startswith("gnss_")})
            if vtol:
                for name in ("tilt_rad","airspeed_m_s","wing_vertical_force_N"):
                    record[name] = state[name]
            if frame:
                record["radio_source_ns"] = receiver_state["sim_ns"]
            if incident and frame:
                record["incident"] = receiver.diagnostics
            log.write(json.dumps(record, separators=(",",":"))+"\n")
            if tick == finish:
                return
        if not incident or receiver.index != len(receiver.commands):
            raise ValueError("assisted scenario did not finish")


def verify(folder, executable, incident=None, reversals=False, history_samples=10, radio_history=0,
           vtol=False, *, scorer=None):
    trace = folder/"events.jsonl"
    with trace.open() as rows:
        data = list(map(json.loads, rows))
    # The original raw signed BMI counts and exact CRSF bytes are replayed into a fresh process.
    requests = "".join(" ".join(map(str, r["imu"]))+" "+(r["radio"] or "-")+"\n" for r in data)
    replay = subprocess.run([executable], input=requests, text=True, stdout=subprocess.PIPE, check=True)
    lines = replay.stdout.splitlines()
    if len(lines) != len(data)+1 or lines[0] != "READY":
        raise ValueError("incomplete native controller replay")
    times, poses, phases = [], [], {}
    published = {0:[0]*9}
    historical_samples = applied_observations = verified_radio_sources = 0
    for tick, (r,line) in enumerate(zip(data,lines[1:])):
        stamp = r["sim_ns"]
        if times and stamp-times[-1] != 2_000_000:
            raise ValueError("missing native 500 Hz input")
        imu_stamp = r.get("imu_sim_ns", r.get("imu_ns"))
        if imu_stamp is not None:
            if stamp-imu_stamp != history_samples*2_000_000:
                raise ValueError("native IMU history differs from the selected flight profile")
            historical_samples += 1
        if r["radio"] and (radio_history or "radio_source_ns" in r):
            if stamp-r["radio_source_ns"] != radio_history*2_000_000:
                raise ValueError("receiver sample history differs from the selected playout profile")
            verified_radio_sources += 1
        if "applied_seq" in r:
            if published.get(r["applied_seq"]) != r["applied"]:
                raise ValueError("Gazebo applied PWM differs from the corresponding native output")
            applied_observations += 1
        if tick % 2 == 0:
            published[tick//2+1] = r["pwm"]
        fields = line.split()
        if fields[:2] != ["PWM",str(tick)] or list(map(int,fields[2:])) != r["pwm"]:
            raise ValueError(f"native controller replay differs at sample {tick}")
        times.append(stamp)
        poses.append((*r["position"],*r["linear_velocity"],yaw_of(r["q"])))
        phases.setdefault(r["phase"],stamp)
    if incident:
        checks, metrics = incident_handling(data, IncidentRadio.from_capture(incident).commands)
    elif vtol:
        from vtol_audit import score_native
        checks, metrics = (scorer or score_native)(data)
    elif reversals:
        checks, metrics = reversal_handling(data, times, phases)
    else:
        checks, metrics = scripted_handling(times, poses, phases, data)
    result = dict(status="passed" if all(checks.values()) else "failed", checks=checks, trajectory=metrics,
                  samples=len(data), replayed_all_pwm=True, history_samples=history_samples,
                  radio_history_samples=radio_history, verified_radio_sources=verified_radio_sources,
                  historical_age_verified_samples=historical_samples,
                  applied_echo_verified_samples=applied_observations, gnss=check_gnss(trace), native_sha256=digest(executable),
                  events_sha256=digest(trace), scorer_sha256=digest(Path(__file__)),
                  motion_scorer_sha256={n:digest(HERE/n) for n in
                                        (("assisted_audit.py","incident_audit.py","vtol_audit.py") if vtol
                                         else ("assisted_audit.py","incident_audit.py"))})
    (folder/"native-result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({k:v for k,v in checks.items() if not v}) if not all(checks.values()) else "All native handling checks passed")
    return all(checks.values())


def reversal_handling(data, times, phases):
    NativePose = namedtuple("NativePose","pos vel yaw tilt")
    poses = []
    for r in data:
        w,x,y,z = r["q"]
        tilt = math.degrees(math.acos(max(-1.,min(1.,1-2*(x*x+y*y)))))
        poses.append(NativePose(r["position"],r["linear_velocity"],yaw_of((w,x,y,z)),tilt))
    def window(start_us,end_us):
        return poses[bisect_left(times,start_us*1000):bisect_left(times,end_us*1000)]
    checks,metrics = reversal_motion(window,{k:t//1000 for k,t in phases.items()})
    checks["native_airborne_outputs"] = all(r["oe"] and not r["stale"] and min(r["pwm"][:3])>1000 for r in data
                                            if phases["hover"]<=r["sim_ns"]<phases["disarm-final"])
    return checks,metrics


def incident_handling(data, commands):
    """Compare scheduled controls with genuine original RX frames and score the earlier outage window."""
    frames = [r for r in data if r["radio"]]
    if len(frames) != len(commands):
        raise ValueError("the original pilot input sequence is incomplete")
    origin = data[0]["sim_ns"]
    delays = []
    for r, command in zip(frames,commands):
        delay = (r["sim_ns"]-origin)//1000-command.elapsed_us
        if not 0 <= delay <= 2000 or r["incident"]["incident_seq"] != command.sequence:
            raise ValueError("replayed pilot timing or sequence differs from original UART capture")
        channels = rc_channels(bytes.fromhex(r["radio"]))
        if tuple(channels[:7]) != command.channels:
            raise ValueError("replayed pilot controls differ from original input")
        delays.append(delay)
    risk_start = next(command.elapsed_us for command in commands if command.sequence==1821)
    boundary = [r for r in data if risk_start-100_000 <= (r["sim_ns"]-origin)//1000 <= risk_start+1_100_000]
    if len(boundary)<600:
        raise ValueError("the replay does not cover the original cutoff")
    lo, hi = min(r["position"][2] for r in boundary), max(r["position"][2] for r in boundary)
    tilt = max(math.degrees(math.acos(max(-1., min(1., 1-2*(r["q"][1]**2+r["q"][2]**2))))) for r in boundary)
    previous_arm = False
    arm_started = latest_radio = None
    active_samples = missing_outputs = 0
    for r in data:
        if r["radio"]:
            armed = rc_channels(bytes.fromhex(r["radio"]))[4] > 1400
            if armed and not previous_arm:
                arm_started = r["sim_ns"]
            previous_arm, latest_radio = armed, r["sim_ns"]
        if previous_arm and r["sim_ns"]-arm_started >= 6_000_000 and r["sim_ns"]-latest_radio < 100_000_000:
            active_samples += 1
            missing_outputs += int(not r["oe"] or r["stale"] or not all(r["pwm"]))
    metrics = dict(original_uart_frames=len(frames), max_schedule_lateness_us=max(delays),
                   original_cutoff_window_z_range_m=[lo,hi], original_cutoff_window_samples=len(boundary),
                   original_cutoff_peak_tilt_deg=tilt, fresh_armed_samples=active_samples,
                   fresh_armed_output_drops=missing_outputs)
    checks = dict(original_controls_and_timing=True,
                  continuously_enabled_at_original_cutoff=all(r["oe"] and not r["stale"] and min(r["pwm"][:3])>1000 for r in boundary),
                  airborne_at_original_cutoff=lo>1 and hi-lo<=.25 and tilt<=25,
                  fresh_armed_outputs_continuous=active_samples>0 and missing_outputs==0)
    return checks, metrics


def scripted_handling(times, poses, phases, data):
    checks, metrics = trajectory(times,poses,phases)
    def disabled(r):
        return not any(r["pwm"])
    def in_phase(name):
        return (r for r in data if r["phase"]==name)
    checks["disarmed_pad"] = all(disabled(r) for r in in_phase("pad"))
    checks["relaunch_outputs"] = any(sum(r["pwm"][:3])>3003 for r in in_phase("relaunch"))
    disarm = phases["disarm"]
    checks["airborne_actuator_freshness"] = all(r["oe"] and not r["stale"] for r in data
                                               if phases["climb"] <= r["sim_ns"] < disarm)
    checks["commanded_disarm"] = all(disabled(r) for r in in_phase("disarm") if r["sim_ns"] >= disarm+6_000_000)
    last = max(r["sim_ns"] for r in data if r["radio"] and r["sim_ns"] < phases["receiver-loss"])
    cutoff = next((r["sim_ns"] for r in in_phase("receiver-loss") if disabled(r)),None)
    lag = None if cutoff is None else (cutoff-last)/1e6
    checks["radio_loss_and_reconnect"] = (lag is not None and 100<=lag<=120 and
                                         all(disabled(r) for r in data if r["sim_ns"]>=cutoff))
    metrics["receiver_cutoff_ms"] = lag
    return checks, metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--firmware", type=Path, required=True, help="native rt-sil executable")
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument("--incident",type=Path,help="original physical Xbox-assisted capture with raw UART evidence")
    scenario.add_argument("--vtol",action="store_true",help="request wing-borne flight then recover hover")
    scenario.add_argument("--reversals",action="store_true",help="run all three full-stick reversal and braking maneuvers")
    parser.add_argument("--history-samples",type=int,choices=(10,30,36,40),default=10,
                        help="historical 2 ms IMU samples (36/40 exercise observed loop delay and margin)")
    parser.add_argument("--radio-history-samples",type=int,choices=(0,16),default=0,
                        help="historical 2 ms sensor states for radio pressure/GNSS (16 for 32 ms playout)")
    parser.add_argument("--guest-token", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--score-only", action="store_true", help="replay an existing capture in the pinned Linux guest")
    args = parser.parse_args()
    if args.radio_history_samples >= args.history_samples:
        parser.error("radio history must fit within the selected IMU history")
    folder, executable = args.output.resolve(), args.firmware.resolve(strict=True)
    if args.score_only:
        raise SystemExit(0 if verify(folder,executable,args.incident,args.reversals,args.history_samples,args.radio_history_samples,args.vtol) else 1)
    if args.guest_token:
        collect(folder, executable, args.guest_token, args.incident, args.reversals, args.history_samples,args.radio_history_samples,args.vtol)
        raise SystemExit(0 if verify(folder,executable,args.incident,args.reversals,args.history_samples,args.radio_history_samples,args.vtol) else 1)
    folder.relative_to(BUILD)
    expected = executable.parent/"board-app/expected.json"
    flash = executable.parent/"board-app/slot-a.flash"
    metadata = json.loads(expected.read_bytes())
    if metadata["profile"]!=("gazebo-realtime-vtol500" if args.vtol else "gazebo-realtime-position500") or metadata["sha256"]!=digest(flash):
        raise ValueError("expected a position-assisted firmware build and matching flash hash")
    plant = LivePlant(folder, gui=False, navigation=True)
    try:
        plant.start_server(publish_port=False)
        names = ("assisted_pilot.py","assisted_incident.py","assisted_audit.py","incident_audit.py","check_assisted_sil.py","live_plant.py",
                 "live_link.hh","stallion.sdf","stallion_system.cc","stallion_forces.hh")
        if args.vtol:
            names += ("vtol_audit.py",)
        (folder/"inputs.json").write_text(json.dumps(dict(native_sha256=digest(executable),flash_sha256=digest(flash),
                                    history_samples=args.history_samples,radio_history_samples=args.radio_history_samples,
                                    sources={name:digest(HERE/name) for name in names}),indent=2)+"\n")
        plant.runtime.execute("python3","-B",inside(Path(__file__)),"--output",inside(folder),
                              "--firmware",inside(executable),"--guest-token",str(plant.token),
                              "--history-samples",str(args.history_samples),
                              "--radio-history-samples",str(args.radio_history_samples),
                              *(["--incident",inside(args.incident)] if args.incident else []),
                              *(["--reversals"] if args.reversals else []), *(["--vtol"] if args.vtol else []))
    finally:
        plant.close()
