"""Forensic replay of the Xbox incident and independent assisted-flight regression scoring."""
import argparse
from bisect import bisect_left, bisect_right
from collections import namedtuple
import hashlib
import json
import math
from pathlib import Path
import statistics
import struct

from assisted_audit import angle_delta, native_truth, yaw_of
import realtime_audit as common
from realtime_audit import require
from stream_link import observation
import stream_wire as wire
from xbox_audit import XboxReports


ROOT=Path(__file__).resolve().parents[3]
Input=namedtuple("Input","at seq channels journal")
Pins=namedtuple("Pins","at seq oe valid motors")
Pose=namedtuple("Pose","sim pos vel yaw tilt echo host arrival post deadline due available session_s",
                defaults=(None,None,0.))
Read=namedtuple("Read","at seq span")


def evidence(folder,meta,original=False):
    """Decode each observation from raw J13 bytes. The failed source has an emergency tail."""
    epoch=meta["initial"]["time_us"]
    def relative(t):
        return (t-epoch)&0xffffffff
    for name in ("events.jsonl","uart.wire"):
        with (folder/name).open("rb") as f:
            require(hashlib.file_digest(f,"sha256").hexdigest()==meta[name+"_sha256"],f"{name} checksum changed")
    raw=common.packets(folder/"uart.wire",b"R",meta["session"])
    sent_packets=((stamp,pkt) for stamp,pkt in common.packets(folder/"uart.wire",b"W",meta["session"])
                  if pkt["kind"] in (wire.PILOT,wire.IMU)) if original else None
    xbox=XboxReports("xbox-assisted") if original else None
    pressure=(None,0,0)
    gnss=(None,common.GNSS_EMPTY,0)
    poses,reads,pins,inputs,status={},{},[],[],[]
    native_gnss,native_pressure={},{}
    offered_axes,forwarded_pwm={},{}
    offered={}
    latest=None
    reading=None
    with (folder/"events.jsonl").open() as f:
        for line in f:
            row=json.loads(line)
            kind=row["kind"]
            if kind=="gamepad" and xbox:
                xbox.poll(row)
                reading=row["reading"]
            if kind=="pilot":
                row["audited_sensor_seq"]=len(poses)
                offered[row["seq"]]=row
                if xbox:
                    stamp,pkt=next(sent_packets)
                    require(pkt["kind"]==wire.PILOT and stamp==row["host_ns"] and pkt["seq"]==row["seq"] and
                            pkt["payload"].hex()==row["frame"],"original controller demand differs on J13")
                    pressure,baro=common.controller_pressure(latest,pressure,row)
                    gnss,fix=common.receiver_gnss(latest,gnss,row)
                    xbox.sent(pkt["seq"],common.rc_channels(pkt["payload"]),row["phase"],stamp,pressure=baro,gnss=fix)
                    row["audited_xinput"]=dict(raw=reading["raw"],age_ms=reading["poll_age_ns"]/1e6,
                                               interlock=reading["interlock_cut"])
            elif kind=="plant":
                latest=s=row["state"]
                if not original:
                    for stamp,value,observed,period,max_age in (
                        (s["gnss_sim_ns"],tuple(s[k] for k in common.GNSS_FIELDS),native_gnss,100_000_000,150_000_000),
                        (s["pressure_sim_ns"],s["pressure_pa"],native_pressure,20_000_000,40_000_000)):
                        if stamp is None:
                            require(not observed,"native sensor disappeared during flight")
                            continue
                        require(0<=s["sim_ns"]-stamp<max_age,"native sensor stale")
                        if observed:
                            prev=next(reversed(observed))
                            require((stamp==prev and value==observed[prev]) or stamp==prev+period,
                                    "native sensor changed at retained epoch or skipped a publication")
                        observed[stamp]=value
                if original:
                    stamp,pkt=next(sent_packets)
                    native,echo,*axes=struct.unpack("<II6h",pkt["payload"])
                    measured=[round(v*2048/9.80665) for v in s["accel"]]
                    measured += [round(v*(180/math.pi)*16.4) for v in s["gyro"]]
                    require(axes==[max(-32768,min(32767,v)) for v in measured] and pkt["kind"]==wire.IMU and (stamp,pkt["seq"],native,echo,axes)==
                            (row["host_ns"],row["input_seq"],s["seq"],s["applied_pwm_seq"],row["axes"]),
                            "original IMU offer or timestamp differs from raw J13")
                    offered_axes[pkt["seq"]]=axes
                    require((not echo and not any(s["pwm_us"]) or echo in forwarded_pwm and
                             s["pwm_us"]==forwarded_pwm[echo]) and bool(s["output_enabled"])==any(s["pwm_us"]),
                            "original plant applied a motor or servo value absent at the physical pins")
                quat=s["quaternion_wxyz"]
                tilt=math.degrees(math.acos(max(-1.,min(1.,1-2*(quat[1]**2+quat[2]**2)))))
                poses[row["input_seq"]]=Pose(s["sim_ns"],s["position"],s["linear_velocity"],yaw_of(quat),tilt,
                                              s["applied_pwm_seq"],row["host_ns"],s["arrival_ns"],s["post_ns"],s["deadline_ns"],
                                              row.get("playout_due_ns"),row.get("incident_sensor_available_ns"),row["flight_s"])
            elif kind in ("spi","rc","pwm","status"):
                stamp,packet=next(raw)
                obs=json.loads(json.dumps(observation(packet)))
                require(row["host_ns"]==stamp and all(row[k]==v for k,v in obs.items()),
                        "journal observation differs from raw J13 capture")
                seq=obs["seq"]
                if kind=="rc":
                    c=common.rc_channels(bytes.fromhex(obs["frame"]))
                    sent=offered.pop(seq,None)
                    if sent is None:
                        require(original and seq==0xfffffffe and c[:7]==[992,992,172,992,172,992,992],
                                "unattributed physical receiver frame")
                        _,emergency=next(sent_packets)
                        require(emergency["seq"]==seq and emergency["payload"].hex()==obs["frame"],
                                "emergency UART differs from J13 request")
                    else:
                        require(sent["frame"]==obs["frame"] and sent["channels"]==c,"UART1 differs from pilot")
                    inputs.append(Input(relative(obs["start_us"]),seq,c,sent))
                elif kind=="spi":
                    if original:
                        require(offered_axes.pop(seq,None)==obs["axes"],"original physical SPI data differs from source")
                    reads[seq]=Read(relative(obs["start_us"]),seq,obs["duration_us"])
                elif kind=="pwm":
                    if original and "forwarded_ns" in row:
                        require(obs["oe_mask"]==0 or obs["oe_mask"]==obs["valid_mask"]==511,
                                "invalid original actuator frame was forwarded")
                        forwarded_pwm[seq]=obs["width_us"] if obs["oe_mask"] else [0]*9
                    pins.append(Pins(relative(obs["rise_us"]),seq,obs["oe_mask"],obs["valid_mask"],
                                     sum(obs["width_us"][:3])))
                else:
                    status.append((relative(obs["time_us"]),obs))
    require(not offered and next(raw,None) is None,"unmatched physical records")
    if xbox:
        require(next(sent_packets,None) is None and xbox.pending is None and
                xbox.frames+1==len(inputs),"incomplete original physical Xbox trace")
    require(inputs and pins and reads and poses,"missing physical or plant stream")
    return inputs,pins,list(reads.values()),poses,status,native_gnss,native_pressure


def forensic(folder):
    meta=json.loads((folder/"result.json").read_bytes())
    require(meta["source"]=="xbox-assisted","expected physical Xbox source")
    radio,pins,spi,poses,status,*_=evidence(folder,meta,original=True)
    off=next(b for a,b in zip(pins,pins[1:]) if a.oe==511 and b.oe==0)
    before=pins[pins.index(off)-1]
    i=bisect_right([s.at for s in spi],off.at)
    a,b=spi[i-1:i+1]
    idx=bisect_right([r.at for r in radio],off.at)
    last,next_radio=radio[idx-1:idx+1]
    fresh=next(r for old,r in reversed(list(zip(radio[:idx-1],radio[1:idx]))) if old.channels[10]!=r.channels[10])
    last_status=max(t for t,_ in status if t<off.at)
    before_counter=next(s["missed"] for t,s in status if t==last_status)
    after_counter=next(s["missed"] for t,s in status if t>off.at)
    echo=next(p for p in poses.values() if p.echo>=off.seq)
    pad=next(iter(poses.values())).pos[2]
    impact=next(p for p in poses.values() if p.sim>echo.sim and p.pos[2]<pad+.03)
    imu_gap=b.at-a.at
    # The bench IMU watchdog is six milliseconds. Internal reason codes are not on these pins.
    checks=dict(missing_imu_spans_cutoff=imu_gap>6000 and off.at>a.at+a.span+6000 and off.at<b.at,
                running_receiver_and_pressure=last.channels[4]==1811 and next_radio.channels[4]==1811 and
                next_radio.at-last.at<100000 and off.at-fresh.at<=80000,
                pinned_stale_before_impact=before.valid==511 and before.motors>3003 and
                echo.pos[2]>pad+.5 and echo.tilt<25 and impact.sim>echo.sim,
                fixture_starvation=after_counter>before_counter)
    metrics=dict(physical_zero_oe_us=off.at,zero_oe_pwm_seq=off.seq,last_valid_pwm_seq=before.seq,
                 last_three_motor_sum_us=before.motors,spi_before_seq=a.seq,spi_before_us=a.at,spi_after_us=b.at,
                 spi_gap_us=imu_gap,prior_receiver_seq=last.seq,next_receiver_seq=next_radio.seq,
                 prior_receiver_channels=last.channels[:7],receiver_gap_us=next_radio.at-last.at,
                 raw_xbox_at_prior_receiver=last.journal["audited_xinput"],
                 pressure_age_us=off.at-fresh.at,missed_slots_before=before_counter,missed_slots_after=after_counter,
                 j13_imu_offer_gap_ms=(poses[b.seq].host-poses[a.seq].host)/1e6,
                 native_arrival_gap_ms=(poses[b.seq].arrival-poses[a.seq].arrival)/1e6,
                 zero_echo_world_height_m=echo.pos[2],zero_echo_tilt_deg=echo.tilt,zero_echo_sim_ns=echo.sim,
                 pad_contact_sim_ns=impact.sim,final_fixture_misses=meta["final"]["missed"],
                 source_status=meta["status"],source_error=meta.get("error"),physical_rc_frames=len(radio))
    return dict(checks=checks,forensics=metrics)


class Flight:
    def __init__(self,trace):
        self.radio,self.pins,spi,poses,_=trace[:5]
        self.t=[r.at for r in spi]
        self.poses=[poses[r.seq] for r in spi]
        self.max_gap=max(b-a for a,b in zip(self.t,self.t[1:]))

    def window(self,start,end):
        i,j=bisect_left(self.t,start),bisect_left(self.t,end)
        require(j-i>=2,"missing SPI-matched flight observations")
        return self.poses[i:j]

    def active(self,start,end):
        rows=[p for p in self.pins if start<=p.at<end]
        require(rows and rows[0].at-start<=8000 and end-rows[-1].at<=8000 and
                all(0<b.at-a.at<=8000 for a,b in zip(rows,rows[1:])),"incomplete airborne PWM coverage")
        return all(p.oe==p.valid==511 and p.motors>3003 for p in rows)


def settled(points):
    a=points[0]
    angles=[0.]
    for u,v in zip(points,points[1:]):
        angles.append(angles[-1]+math.degrees(angle_delta(v.yaw,u.yaw)))
    return dict(xy_wander_m=max(math.dist(p.pos[:2],a.pos[:2]) for p in points),
                z_wander_m=max(abs(p.pos[2]-a.pos[2]) for p in points),
                max_xy_speed_m_s=max(math.hypot(*p.vel[:2]) for p in points),
                max_z_speed_m_s=max(abs(p.vel[2]) for p in points),
                heading_span_deg=max(angles)-min(angles))


def stopped(m):
    return all(m[k]<=.25 for k in ("xy_wander_m","z_wander_m","max_xy_speed_m_s","max_z_speed_m_s")) and m["heading_span_deg"]<=10


def source_delay(new,old,meta):
    count=meta.get("incident_sensor_delay_samples")
    if count is None:
        require(all(p.available is None for p in new.values()),"undeclared incident delay injection")
        return None
    require(count==len(old) and meta["sensor_playout_ns"]==32_000_000,"wrong original delay challenge sample count or reserve")
    base=old[1].host-old[1].deadline
    slips={}
    for seq,p in new.items():
        if seq>count:
            require(p.available is None,"invented extra original delay observations")
            continue
        orig=old[seq]
        slip=max(0,orig.host-orig.deadline-base)
        available=p.due-32_000_000+slip
        require(p.available==available and p.host>=available,"changed original delay or premature physical IMU offer")
        slips[seq]=slip
    require(len(slips)==count and max(slips.values())>32_000_000 and 18202 in slips,
            "capture did not exercise the full measured sensor delay challenge")
    return dict(samples=len(slips),maximum_source_slip_ms=max(slips.values())/1e6,
                source_slip_at_interrupted_read_ms=slips[18202]/1e6,
                offers_with_slip_above_reserve=sum(t>32_000_000 for t in slips.values()))


def replay_schedule(inputs,poses,first):
    """Each historic pilot frame is sent on the first eligible sole 2 ms source epoch after GO."""
    epoch=first
    max_late=0.
    for r in inputs:
        demand=r.journal["incident_elapsed_us"]
        while epoch in poses and poses[epoch].session_s < demand/1e6:
            epoch+=1
        require(epoch in poses and r.journal["audited_sensor_seq"]==epoch,"incident input missed its first eligible source epoch")
        max_late=max(max_late,poses[epoch].session_s*1e6-demand)
        epoch+=1
    return max_late


def replay_offsets(flight,original,original_epoch):
    inputs=flight.radio[:-1]  # The runner sends its own final shutdown frame after the original emergency.
    require(flight.radio[-1].journal["phase"]=="shutdown" and len(inputs)==len(original),"incident input count differs")
    offsets=[]
    for new,old in zip(inputs,original):
        row=new.journal
        elapsed=old.at-original[0].at
        require(new.channels[:7]==old.channels[:7] and row["incident_origin_us"]==(original_epoch+original[0].at)&0xffffffff and
                (row["incident_seq"],row["incident_elapsed_us"])==(old.seq,elapsed) and
                row["incident_start_us"]==(original_epoch+old.at)&0xffffffff,
                "replay differs from original physical axes, arm switch or epoch")
        offsets.append(new.at-inputs[0].at-elapsed)
    # Wire timestamps live in separate physical sessions. Report residual relative to first received frame.
    require(all(a.at<b.at for a,b in zip(inputs,inputs[1:])),"out-of-order incident inputs")
    return inputs,offsets


def score_incident(flight,original,original_epoch):
    inputs,offsets=replay_offsets(flight,original,original_epoch)
    require(original[-1].seq==0xfffffffe and len(inputs)>=2330,"missing original emergency or postincident triggers")
    # These source sequence boundaries describe the actual full-right press and following neutral interval.
    origin=inputs[0].at
    right_start=inputs[1773-1].at
    right_end=inputs[1851-1].at
    require(all(r.channels[0]>=1750 for r in inputs[1773-1:1851]),"source full-right interval changed")
    recovery=flight.window(right_end+3_000_000,right_end+4_000_000)
    np=settled(recovery)
    before=flight.window(right_start-300000,right_start)
    start_z=statistics.median(p.pos[2] for p in before)
    through=flight.window(right_start,right_end+4_000_000)
    up=flight.window(inputs[2122-1].at,inputs[2156-1].at+300000)
    down=flight.window(inputs[2162-1].at+700000,inputs[2162-1].at+1500000)
    require(all(r.channels[6]>=1750 for r in inputs[2122-1:2156]) and
            all(r.channels[6]<=235 for r in inputs[2162-1:2330]), "source full-trigger reversal changed")
    rise=max(p.vel[2] for p in up)
    fall=min(p.vel[2] for p in down)
    emergency=inputs[-1].at
    disable=[p for p in flight.pins if p.at>=emergency+620 and p.oe==0]
    checks=dict(original_receiver_channels=True,receiver_timing_replay=max(map(abs,offsets))<=20000,
                active_through_incident=flight.active(origin+6_000_000,origin+42_000_000),
                incident_hover_recovery=stopped(np) and max(abs(p.pos[2]-start_z) for p in through)<=.25,
                incident_bounded_tilt=max(p.tilt for p in through)<=25,
                postincident_trigger_reversal=rise>.25 and fall<-.25 and
                flight.active(inputs[2122-1].at,inputs[2162-1].at+1000000),
                final_emergency_disarm=bool(disable) and disable[0].at-emergency-620<=6000 and
                all(p.oe==0 for p in flight.pins if p.at>=disable[0].at))
    return checks,dict(replayed_frames=len(inputs),max_wire_epoch_error_us=max(map(abs,offsets)),
                       p99_wire_epoch_error_us=sorted(map(abs,offsets))[math.ceil(.99*len(offsets))-1],
                       original_cutoff_response_max_tilt_deg=max(p.tilt for p in through),
                       original_cutoff_response_max_height_error_m=max(abs(p.pos[2]-start_z) for p in through),
                       postincident_peak_climb_m_s=rise,postincident_descent_m_s=fall,neutral_recovery=np)


REVERSE_PHASES=("pad","arm","climb","hover","full-right","full-left","neutral-left",
                "full-forward","full-back","neutral-back","full-left-again","full-right-again",
                "neutral-right","disarm-final","shutdown")


REVERSE_AXES={"full-right":(0,1),"full-left":(0,-1),"full-forward":(1,1),"full-back":(1,-1),
          "full-left-again":(0,-1),"full-right-again":(0,1)}


def reversal_motion(window,phases):
    """Score ENU truth relative to actual command epochs (microseconds) on either target."""
    checks,metrics={},{}
    for name,(axis,direction) in REVERSE_AXES.items():
        next_name=REVERSE_PHASES[REVERSE_PHASES.index(name)+1]
        p=window(phases[name],phases[next_name])
        tail=window(phases[next_name]-1000000,phases[next_name])
        # Rotate horizontal velocity to the heading at the first physical UART command.
        yaw=p[0].yaw+(0 if axis==1 else -math.pi/2)
        speed=[direction*(q.vel[0]*math.cos(yaw)+q.vel[1]*math.sin(yaw)) for q in tail]
        cross=[q.vel[1]*math.cos(yaw)-q.vel[0]*math.sin(yaw) for q in tail]
        east,north=p[0].pos[:2]
        lateral=max(abs((q.pos[1]-north)*math.cos(yaw)-(q.pos[0]-east)*math.sin(yaw)) for q in p)
        travel=[direction*((q.pos[0]-east)*math.cos(yaw)+(q.pos[1]-north)*math.sin(yaw)) for q in p]
        # A true reversal can continue moving briefly in its previous direction before stopping.
        returned=travel[-1]-min(travel)
        heading=max(abs(math.degrees(angle_delta(q.yaw,p[0].yaw))) for q in p)
        checks[name+"_response"]=statistics.median(speed)>=.35 and speed[-1]>=.35 and heading<=10 and lateral<=.5 and returned>.5
        metrics[name]=dict(last_second_median_signed_m_s=statistics.median(speed),final_signed_m_s=speed[-1],
                           max_cross_speed_m_s=max(map(abs,cross)),max_heading_error_deg=heading,
                           max_lateral_departure_m=lateral,directional_travel_after_braking_m=returned)
    for name in ("neutral-left","neutral-back","neutral-right"):
        next_name=REVERSE_PHASES[REVERSE_PHASES.index(name)+1]
        p=window(phases[name]+3000000,phases[next_name])
        metrics[name]=settled(p)
        checks[name+"_stops"]=stopped(metrics[name])
    e=window(phases["hover"]+3000000,phases["disarm-final"])
    z=e[0].pos[2]
    metrics.update(peak_tilt_deg=max(p.tilt for p in e),
                   peak_speed_m_s=max(math.hypot(*p.vel[:2]) for p in e),
                   max_height_error_m=max(abs(p.pos[2]-z) for p in e))
    pad=window(phases["pad"],phases["arm"])
    arm=window(phases["arm"],phases["climb"])
    checks.update(hover_and_armed_idle=z-statistics.median(p.pos[2] for p in pad)>.5 and
                  max(p.pos[2] for p in arm)-pad[0].pos[2]<=.1,
                  reversal_attitude_and_height=metrics["peak_tilt_deg"]<=25 and metrics["peak_speed_m_s"]<=2 and
                  metrics["max_height_error_m"]<=.25)
    return checks,metrics


def score_reversals(flight):
    phases={}
    prior=None
    for r in flight.radio:
        phase=r.journal["phase"]
        if phase not in phases:
            require(len(phases)<len(REVERSE_PHASES) and phase==REVERSE_PHASES[len(phases)],
                    f"unexpected reversal phase {phase}")
            phases[phase]=r.at
        require(phase==next(reversed(phases)) and (prior is None or 0<r.at-prior<100000),
                "nonconsecutive reversal commands")
        prior=r.at
        armed=phase not in ("pad","disarm-final","shutdown")
        c=[992,992,172,992,1811 if armed else 172,992 if phase=="shutdown" else 1811,1524 if phase=="climb" else 992]
        if phase in REVERSE_AXES:
            axis,direction=REVERSE_AXES[phase]
            c[axis]=1811 if direction>0 else 172
        require(c==r.channels[:7],f"{phase}: incorrect full-scale, neutral or arming channels")
    require(tuple(phases)==REVERSE_PHASES,"incomplete full-stick reversal sequence")
    duration=(1,1.2,4,4,3,4,5,3,4,5,3,4,5)
    checks=dict(full_scale_timing=all(abs((phases[b]-phases[a])/1e6-d)<=.10
                                     for a,b,d in zip(REVERSE_PHASES,REVERSE_PHASES[1:],duration)))
    pose_checks,metrics=reversal_motion(flight.window,phases)
    checks.update(pose_checks)
    metrics["phase_uart_us"]=phases
    motor_off=[p for p in flight.pins if p.at>=phases["disarm-final"]+620 and not p.oe]
    checks.update(all_nine_active=flight.active(phases["hover"],phases["disarm-final"]),
                  disarm_cutoff=bool(motor_off) and motor_off[0].at-phases["disarm-final"]-620<=6000 and
                  all(not p.oe for p in flight.pins if p.at>=motor_off[0].at))
    return checks,metrics


def audit(folder,meta):
    source=meta["source"]
    require(source in ("assisted-incident","assisted-ringdown","assisted-reversals"),"unrecognized incident regression source")
    result=common.audit(folder,meta)
    raw=evidence(folder,meta)
    flight=Flight(raw)
    if source in ("assisted-incident","assisted-ringdown"):
        origin=ROOT/meta["incident_capture"]
        orig_meta=json.loads((origin/"result.json").read_bytes())
        require(orig_meta["source"]=="xbox-assisted" and
                (orig_meta["events.jsonl_sha256"],orig_meta["uart.wire_sha256"])==
                (meta["incident_events_sha256"],meta["incident_wire_sha256"]),"incident capture provenance mismatch")
        old=evidence(origin,orig_meta,original=True)
        if source == "assisted-ringdown":
            from hover_ringdown import board_frames, compare_windows, evaluate
            inputs, offsets = replay_offsets(flight, old[0], orig_meta["initial"]["time_us"])
            reference = evaluate(board_frames(origin, orig_meta))
            attitude = compare_windows(evaluate(board_frames(folder, meta)),reference["windows"])
            checks = dict(attitude["checks"], original_receiver_channels=True,
                          receiver_timing_replay=max(map(abs, offsets))<=20000)
            metrics = dict(ringdown=attitude, replayed_frames=len(inputs),
                           max_wire_epoch_error_us=max(map(abs, offsets)))
        else:
            checks,metrics=score_incident(flight,old[0],orig_meta["initial"]["time_us"])
        metrics["max_source_schedule_lateness_us"]=replay_schedule(flight.radio[:-1],raw[3],15)
        checks["first_eligible_post_go_epochs"]=True
        challenge=source_delay(raw[3],old[3],meta)
        if challenge is not None:
            checks["original_physical_sensor_delay_challenge"]=True
            metrics["source_delay_challenge"]=challenge
    else:
        checks,metrics=score_reversals(flight)
    checks["continuous_physical_imu"]=flight.max_gap<6000
    metrics["max_spi_interburst_us"]=flight.max_gap
    sensor_checks,sensor_metrics=native_truth({p.sim:(*p.pos,*p.vel) for p in raw[3].values()},*raw[5:])
    checks.update(sensor_checks)
    metrics.update(sensor_metrics)
    result["checks"].update(checks)
    result["incident_regression"]=metrics
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture",type=Path)
    parser.add_argument("--forensic",action="store_true")
    args=parser.parse_args()
    result=(forensic(args.capture) if args.forensic else
            audit(args.capture,json.loads((args.capture/"result.json").read_bytes())))
    print(json.dumps(result,indent=2))
    raise SystemExit(not all(result["checks"].values()))
