"""Run the native 500 Hz GUI/transport test against a synthetic PWM producer."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
from queue import Queue
import socket
import statistics
import subprocess
import threading
import time

from live_plant import COMMAND, LivePlant, ZERO
from runtime import HERE, IMAGE, ROOT

GROUND = (1000,1000,1500,1000,1500,1500,1500,1500,1500)
SERVOS = (1000,1000,1500,1450,1800,1700,1300,1500,1500)
LIFT = (1550,1550,1680,1000,1500,1500,1500,1500,1500)


def commanded(t):
    if t < .6: return ZERO
    if t < 1.1: return SERVOS
    if t < 1.65: return ZERO
    if t < 2.5: return LIFT
    if t < 2.8: return None  # Frozen transport. No synthetic samples or off frame.
    if t < 4: return ZERO
    return GROUND if t % 1 >= .1 else (*GROUND[:3], 1010, 1510, *GROUND[5:])


def stats(values):
    values = sorted(values)
    if not values: return {}
    return dict(n=len(values), median=statistics.median(values),
                p99=values[min(len(values)-1, int(.99*len(values)))], maximum=values[-1])


def producer(plant, start, stop, folder, errors):
    seq, deadline, injected = 0, start, False
    try:
        with (folder / "host-pwm.csv").open("x", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["seq", "host_ns", *[f"ch{i}_us" for i in range(9)]])
            while not stop.is_set():
                diff = deadline-time.perf_counter_ns()
                if diff > 0: time.sleep(diff*1e-9)
                if stop.is_set(): break
                now = time.perf_counter_ns()
                elapsed = (now-start)*1e-9
                widths = commanded(elapsed)
                if widths is not None:
                    seq += 1
                    at = plant.pwm(seq, widths)
                    writer.writerow([seq,at,*widths])
                if not injected and elapsed >= 1.45:
                    # Bypass the Python checks and try to apply full thrust through
                    # replay, an old timestamp, a future timestamp and a foreign port.
                    with plant.lock, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as other:
                        for badseq, stamp in ((seq,plant.ref),(seq+10000,1),(seq+10000,2**63)):
                            plant.sock.send(COMMAND.pack(b"SLP1",plant.token,badseq,now,stamp,*([2000]*9)))
                        msg = COMMAND.pack(b"SLP1",plant.token,seq+10000,now,plant.ref,*([2000]*9))
                        other.sendto(msg, plant.sock.getpeername())
                        # The independent pacing channel also rejects replay, out-of-range
                        # correction, a nonzero reserved word and a foreign sender.
                        for n,trim,reserved in ((100,2000,0),(102,4001,0),(102,2000,1)):
                            plant.sock.send(COMMAND.pack(b"SLC1",plant.token,n,now,plant.ref,
                                                         trim,reserved,*ZERO[2:]))
                        other.sendto(COMMAND.pack(b"SLC1",plant.token,102,now,plant.ref,
                                                  4000,*ZERO[1:]),plant.sock.getpeername())
                    injected=True
                # Drop missed producer slots, never burst old PWM frames.
                deadline+=max(1,(now-deadline)//4_000_000+1)*4_000_000
    except Exception as exc:
        errors.append(repr(exc))


def run(folder, seconds, gui):
    observations, errors = [], []
    with LivePlant(folder, gui=gui) as plant:
        pending=Queue(maxsize=2048)
        def log_states():
            try:
                with (folder/"observations.jsonl").open("x") as capture:
                    last_flush=time.perf_counter_ns()
                    while True:
                        obs=pending.get()
                        if obs is None: break
                        capture.write(json.dumps(obs,separators=(",",":"))+"\n")
                        if obs["arrival_ns"]-last_flush>=1_000_000_000:
                            capture.flush(); os.fsync(capture.fileno())
                            last_flush=obs["arrival_ns"]
                    capture.flush(); os.fsync(capture.fileno())
            except Exception as exc:
                errors.append(repr(exc))
        recorder=threading.Thread(target=log_states)
        recorder.start()
        start = time.perf_counter_ns()
        stop = threading.Event()
        tx = threading.Thread(target=producer,args=(plant,start,stop,folder,errors))
        tx.start()
        shot = None
        pace_seq = 100
        try:
            while (time.perf_counter_ns()-start)*1e-9 < seconds:
                obs = plant.recv(timeout=.5)
                obs["elapsed_s"] = (obs["arrival_ns"]-start)*1e-9
                if pace_seq==100 and obs["elapsed_s"]>=.65:
                    plant.pace(pace_seq,1000)
                    pace_seq+=1
                elif pace_seq==101 and obs["elapsed_s"]>=1.15:
                    plant.pace(pace_seq,-1000)
                    pace_seq+=1
                observations.append(obs)
                pending.put_nowait(obs)
                if gui and shot is None and obs["elapsed_s"] > 2.05:
                    def snapshot():
                        try: plant.runtime.snapshot("takeoff")
                        except Exception as exc: errors.append(repr(exc))
                    shot=threading.Thread(target=snapshot)
                    shot.start()
        finally:
            stop.set(); tx.join()
            if recorder.is_alive():
                pending.put(None,timeout=5)
                recorder.join()
            if shot: shot.join()
    obs=observations
    series=lambda lo,hi:[s for s in obs if lo <= s["elapsed_s"] < hi]
    supported=series(.1,.5); tilted=series(.98,1.08); lifting=series(2.40,2.49)
    frozen=series(2.66,2.77); recovered=series(2.87,2.98)
    drift=(obs[-1]["sim_ns"]-obs[0]["sim_ns"])/(obs[-1]["arrival_ns"]-obs[0]["arrival_ns"])
    rejected=obs[-1]["rejected"]-obs[0]["rejected"]
    gaps=[b["seq"]-a["seq"]-1 for a,b in zip(obs,obs[1:])]
    applied={s["applied_pwm_seq"]:s for s in reversed(obs) if s["applied_pwm_seq"]}
    with (folder/"host-pwm.csv").open() as file:
        tx_rows={int(r["seq"]):r for r in csv.DictReader(file)}
    run_seconds=(obs[-1]["arrival_ns"]-obs[0]["arrival_ns"])*1e-9
    producer_hz=len(tx_rows)/(run_seconds-.30)  # Deliberate 300 ms transport freeze.
    matched=all(seq in tx_rows and s["pwm_us"]==[int(tx_rows[seq][f"ch{i}_us"]) for i in range(9)]
                and s["pwm_host_ns"]==int(tx_rows[seq]["host_ns"]) for seq,s in applied.items())
    tick=lambda group,fn:bool(group) and all(fn(s) for s in group)
    def wall_period(lo,hi,period):
        samples=series(lo,hi)
        return len(samples)>10 and all(b["sim_ns"]-a["sim_ns"]==2_000_000 and
            b["deadline_ns"]-a["deadline_ns"]==period for a,b in zip(samples,samples[1:]))
    checks=dict(
        stationary_support=tick(supported,lambda s: abs(s["position"][2]-.1)<.003 and
                                abs(s["accel"][2]-9.80665)<.05 and max(map(abs,s["gyro"]))<.005),
        commanded_joints=tick(tilted,lambda s: s["tilt_rad"][0]>.55 and s["tilt_rad"][1]>.10 and
                        all(sign*value>.12 for sign,value in zip((-1,1),s["joint_rad"][2:4]))),
        observed_takeoff=tick(lifting,lambda s:s["position"][2]>.65 and s["linear_velocity"][2]>1),
        stale_cutoff=tick(frozen,lambda s:s["link_stale"] and not s["output_enabled"] and
                         s["applied_pwm_seq"]==0 and s["pwm_us"]==list(ZERO)),
        disarmed_recovery=tick(recovered,lambda s:not s["link_stale"] and not s["output_enabled"]
                               and s["applied_pwm_seq"]>0),
        only_negative_packets_rejected=(rejected==8),
        wall_pacing_applied_and_expired=(wall_period(.8,1.1,1_998_000) and
                                         wall_period(1.35,2.9,2_002_000) and
                                         wall_period(3.5,4.5,2_000_000)),
        no_uncommanded_freeze=tick(series(.10,2.5)+series(2.87,seconds),lambda s:not s["link_stale"]),
        every_observed_frame_matches_submitted_widths=bool(applied) and matched,
        pwm_producer_near_250hz=245<=producer_hz<=255,
        complete_native_sequence=all(n==0 for n in gaps),
        mean_wall_rate_within_two_percent=.98<=drift<=1.02, workers=not errors,
        native_gui_snapshot=(not gui or (folder/"takeoff/stallion.png").is_file()))
    new_acks=list(applied.values())
    measured=dict(samples=len(obs),duration_sim_s=(obs[-1]["sim_ns"]-obs[0]["sim_ns"])*1e-9,
                  qpc_real_time_factor=drift,missing=sum(max(0,n) for n in gaps),rejected=rejected,
                  max_height_m=max(s["position"][2] for s in obs),host_command_count=len(tx_rows),
                  pwm_producer_hz_during_active_segments=producer_hz,
                  distinct_observed_command_count=len(applied),superseded=obs[-1]["superseded"],
                  windows_interarrival_ms=stats([(b["arrival_ns"]-a["arrival_ns"])*1e-6 for a,b in zip(obs,obs[1:])]),
                  native_deadline_to_publication_ms=stats([(s["source_wall_ns"]-s["deadline_ns"])*1e-6 for s in obs]),
                  host_command_to_first_physics_observation_ms=stats([(s["arrival_ns"]-s["pwm_host_ns"])*1e-6 for s in new_acks]))
    result=dict(status="pass" if all(checks.values()) else "fail",checks=checks, measured=measured,
                errors=errors, gui=gui,scope="Host-generated PWM and native Gazebo; no hardware.",
                command=list(__import__("sys").argv),image=IMAGE,
                commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
                sources={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in
                        [HERE/n for n in ("live_link.hh","live_plant.py","check_live_plant.py",
                                          "unalaska.sdf","unalaska_forces.hh","stallion_system.cc","runtime.py")]})
    (folder/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
    return all(checks.values())


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--seconds",type=float,default=15)
    p.add_argument("--headless",action="store_true")
    args=p.parse_args()
    if not 5<=args.seconds<=600: p.error("Duration must be between 5 and 600 seconds")
    raise SystemExit(0 if run(args.output,args.seconds,not args.headless) else 1)
