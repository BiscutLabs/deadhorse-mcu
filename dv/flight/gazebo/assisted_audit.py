"""Replay assisted handling using physical UART, SPI and motor pins and independent Gazebo truth."""
import argparse
from bisect import bisect_left
import json
import math
from pathlib import Path
import statistics

import realtime_audit
from altitude_audit import nearest
from realtime_audit import GNSS_FIELDS, rc_channels, require


# Receiver loss is a duration of physical radio silence between relaunch and reconnect.
PHASES = ("pad","arm","climb","hover","forward","brake-forward","back","brake-back","right","brake-right",
          "left","brake-left","yaw","brake-yaw","forward-rotated","brake-rotated","descend",
          "brake-descend","disarm","rearm-pad","relaunch","reconnect","disarm-final","shutdown")
NS = 1_000_000_000
STEP = 2_000_000


def controls(phase):
    # CH1 right, CH2 forward, CH3 idle, CH4 left yaw, CH5 arm, CH6 assisted, CH7 climb.
    c = [992,992,172,992,172 if phase in ("pad","disarm","disarm-final","shutdown") else 1811,1811,992]
    if phase == "shutdown":
        c[5] = 992
    demand = {"climb":(6,.65), "descend":(6,-.5), "right":(0,.5), "left":(0,-.5),
              "forward":(1,.5), "forward-rotated":(1,.5), "back":(1,-.5),
              "yaw":(3,-.6), "relaunch":(6,.6)}
    if phase in demand:
        ch,x = demand[phase]
        c[ch] = 992 + round(x*(819 if x>0 else 820))
    return c


def yaw_of(quat):
    w,x,y,z = quat
    require(abs(sum(v*v for v in quat)-1) < 1e-5, "invalid Gazebo quaternion")
    return math.atan2(2*(w*z+x*y),1-2*(y*y+z*z))


def angle_delta(a,b):
    return math.atan2(math.sin(a-b),math.cos(a-b))


def heading_span(points):
    heading=low=high=0.
    for a,b in zip(points,points[1:]):
        heading+=math.degrees(angle_delta(b[6],a[6]))
        low=min(low,heading)
        high=max(high,heading)
    return high-low


def trajectory(times, poses, phase):
    """Ground truth tuples contain ENU position, ENU velocity and mathematical yaw radians."""
    idx = {p:bisect_left(times,t) for p,t in phase.items()}
    require(idx["disarm-final"] < len(times), "trajectory ended before the final disarm")
    pad_points = poses[idx["pad"]:idx["arm"]]
    require(len(pad_points) >= 2, "missing assisted pad observations")
    pad = tuple(statistics.median(r[k] for r in pad_points) for k in range(3))
    checks, metrics = {}, {"pad_enu_m":pad}
    neutral = poses[idx["arm"]:idx["climb"]]
    require(neutral, "missing arm-neutral trajectory")
    checks["no_uncommanded_takeoff"] = max(abs(p[2]-pad[2]) for p in neutral) <= .10
    for up,after,sign in (("climb","hover",1),("descend","brake-descend",-1)):
        start,end = idx[up],idx[after]
        moved = sign*(poses[end][2]-poses[start][2])
        checks[up+"_direction"] = moved>.5 and max(abs(p[5]) for p in poses[start:end]) < 2
        metrics[up+"_signed_travel_m"] = moved
    # Score in the initial heading of each individual command; FLU right is negative body Y.
    for move,release,fwd,right in (("forward","brake-forward",1,0),("back","brake-back",-1,0),
                                   ("right","brake-right",0,1),("left","brake-left",0,-1),
                                   ("forward-rotated","brake-rotated",1,0)):
        start,end = idx[move],idx[release]
        a,b = poses[start],poses[end]
        ex,nx = fwd*math.cos(a[6])+right*math.sin(a[6]), fwd*math.sin(a[6])-right*math.cos(a[6])
        east,north = b[0]-a[0],b[1]-a[1]
        along,across = east*ex+north*nx, east*nx-north*ex
        speed = max(math.hypot(p[3],p[4]) for p in poses[start:end])
        span=heading_span(poses[start:end+1])
        checks[move+"_body_translation"] = along>.5 and abs(across)<=.5 and speed<=2 and span<=10
        metrics[move] = dict(projected_m=along,cross_m=across,peak_horizontal_m_s=speed,
                             initial_heading_deg=math.degrees(a[6]),heading_span_deg=span)
    neutral_pairs = (("hover","forward"),("brake-forward","back"),("brake-back","right"),
                     ("brake-right","left"),("brake-left","yaw"),("brake-yaw","forward-rotated"),
                     ("brake-rotated","descend"),("brake-descend","disarm"))
    for name,next_name in neutral_pairs:
        begin, end = idx[name],idx[next_name]
        settle = bisect_left(times,phase[name]+3*NS)
        require(end-settle>=NS//STEP, f"{name}: missing settled observations")
        anchor = poses[settle]
        xy = max(math.hypot(p[0]-anchor[0],p[1]-anchor[1]) for p in poses[settle:end])
        z = max(abs(p[2]-anchor[2]) for p in poses[settle:end])
        coast = math.hypot(anchor[0]-poses[begin][0],anchor[1]-poses[begin][1])
        stable=poses[settle:end]
        speed=max(math.hypot(p[3],p[4]) for p in stable)
        climb_speed=max(abs(p[5]) for p in stable)
        span=heading_span(stable)
        checks[name+"_holds_position"] = xy<=.25 and z<=.25 and speed<=.25 and climb_speed<=.25 and span<=10
        metrics[name] = dict(max_settled_xy_drift_m=xy,max_settled_z_drift_m=z,travel_until_settled_xy_m=coast,
                             max_settled_horizontal_m_s=speed,max_settled_vertical_m_s=climb_speed,
                             settled_heading_span_deg=span)
    a,b = idx["yaw"],idx["brake-yaw"]
    origin = poses[a]
    # Unwrap the observed rotation to avoid mistaking a large left spin for a right turn.
    yaw = math.degrees(sum(angle_delta(poses[i+1][6],poses[i][6]) for i in range(a,b)))
    drift = max(math.hypot(p[0]-origin[0],p[1]-origin[1]) for p in poses[a:b+1])
    rotation = math.degrees(angle_delta(poses[idx["forward-rotated"]][6],poses[idx["forward"]][6]))
    checks["right_yaw_without_translation"] = yaw <= -35 and drift <= .35
    checks["rotated_heading_retained"] = rotation <= -35
    metrics.update(right_yaw_deg=yaw,yaw_peak_translation_m=drift,rotated_forward_heading_delta_deg=rotation)
    # A controller whose Z drifts monotonically during each translation is not maintaining altitude.
    stable = bisect_left(times,phase["hover"]+3*NS)
    hold_z = poses[stable][2]
    error = max(abs(p[2]-hold_z) for p in poses[stable:idx["descend"]])
    checks["height_during_level_maneuvers"] = error <= .25
    metrics["level_maneuvers_max_height_error_m"] = error
    return checks,metrics


def pin_evidence(pwm, phases, last_before_loss):
    # StreamPwm reports the previous rise at the next enabled rise. At rearm after a
    # disable it carries the old reference but the current OE, no valid pulse or width.
    # The periodic zero-OE records span the intervening time in their own clock.
    chronological=[]
    interrupted=0
    for row in pwm:
        t,oe,valid,motors=row
        if chronological and t<=chronological[-1][0]:
            previous_time,previous_oe,_,_=chronological[-1]
            require(interrupted==0 and (oe,valid,motors,previous_oe)==(511,0,0,0)
                    and phases["disarm"]-4000<=t<=phases["disarm"]+6620
                    and abs(previous_time-phases["rearm-pad"])<=8000,
                    "unexplained assisted PWM timestamp regression")
            interrupted+=1
            continue
        chronological.append(row)
    pwm=chronological
    def between(start,end):
        return [p for p in pwm if start<=p[0]<end]
    def off_deadline(start,stop):
        times=[t for t,oe,_,_ in between(start,stop) if oe==0]
        require(times, "no physical all-nine-output cutoff")
        require(not any(oe for _,oe,_,_ in between(times[0],stop)), "assisted outputs reenabled without arm")
        return times[0]
    require(pwm and all(0<b[0]-a[0]<=8000 for a,b in zip(pwm,pwm[1:])), "missing assisted PWM observations")
    airborne=between(phases["hover"],phases["disarm"])
    require(airborne, "missing airborne actuator pins")
    first_off=off_deadline(phases["disarm"]+620,phases["rearm-pad"])
    off_after_loss=off_deadline(last_before_loss,pwm[-1][0]+1)
    lag=off_after_loss-last_before_loss
    relaunch=between(phases["relaunch"],last_before_loss)
    pad=between(phases["pad"],phases["arm"]+620)
    arm=between(phases["arm"]+620,phases["climb"])
    checks=dict(all_nine_active_nonidle=all(oe==valid==511 and motors>3003 for _,oe,valid,motors in airborne),
                disarmed_pad_pins=bool(pad) and all(oe==0 for _,oe,_,_ in pad),
                neutral_arm_idles_motors=any(oe==valid==511 for _,oe,valid,_ in arm) and
                all(motors<=3003 for _,_,_,motors in arm),
                commanded_disarm_pins=first_off-phases["disarm"]-620<=6000,
                reacquired_after_explicit_arm=any(oe==valid==511 and motors>3003 for _,oe,valid,motors in relaunch),
                radio_loss_and_reconnect=100000<=lag<=120000 and any(
                    phases["reconnect"]<=t<phases["disarm-final"] and oe==0 for t,oe,_,_ in pwm)
                and pwm[-1][0]>=phases["shutdown"]+620)
    return checks,dict(airborne_pwm_frames=len(airborne),incomplete_prior_epoch_reports_at_rearm=interrupted,
                       minimum_three_motor_sum_us=min(r[3] for r in airborne),
                       disarm_after_final_uart_bit_us=first_off-phases["disarm"]-620,radio_loss_cutoff_us=lag)


def native_truth(truth, gnss, pressure):
    """Compare native sensors at their measurement epochs to ENU rigid-body position and velocity."""
    fix_matches=[(values,truth[t]) for t,values in gnss.items() if t in truth]
    baro_matches=[(v,truth[t][2]) for t,v in pressure.items() if t in truth]
    require(fix_matches and baro_matches and len(gnss)-len(fix_matches)<=1 and
            len(pressure)-len(baro_matches)<=1, "unmatched assisted native measurements")
    xy_error=max(max(abs(g[0]-p[0]),abs(g[1]-p[1])) for g,p in fix_matches)
    velocity_error=max(max(abs(g[2]-p[3]),abs(g[3]-p[4])) for g,p in fix_matches)
    pressure_error=max(abs(pa-101325*(1-.0065*z/288.15)**(9.80665/(287.05*.0065))) for pa,z in baro_matches)
    return (dict(gnss_matches_truth=xy_error<=.05 and velocity_error<=.05,pressure_matches_truth=pressure_error<2),
            dict(native_fix_count=len(fix_matches),gnss_max_component_error_m=xy_error,
                 gnss_max_component_error_m_s=velocity_error,pressure_peak_error_pa=pressure_error))


def score(rows, epoch):
    times,poses,spi,pwm=[],[],[],[]
    offered,imu,phase,gnss,pressure={},{},{},{},{}
    previous_rc = last_before_loss = None
    last_fix = last_pressure = None
    def relative(t):
        return (t-epoch)&0xffffffff
    for row in rows:
        k=row["kind"]
        if k=="plant":
            s=row["state"]
            now=s["sim_ns"]
            point=(*s["position"],*s["linear_velocity"],yaw_of(s["quaternion_wxyz"]))
            require(all(math.isfinite(n) for n in point) and (not times or now-times[-1]==STEP),
                    "missing assisted plant truth")
            times.append(now)
            poses.append(point)
            imu[row["input_seq"]]=now
            for stamp,values,collection,previous,period,age in (
                    (s["gnss_sim_ns"],tuple(s[key] for key in GNSS_FIELDS),gnss,last_fix,100_000_000,150_000_000),
                    (s["pressure_sim_ns"],s["pressure_pa"],pressure,last_pressure,20_000_000,40_000_000)):
                if stamp is None:
                    require(previous is None and now-times[0]<age, "missing assisted native sensor")
                    continue
                require(0<=now-stamp<age and (previous is None or stamp in (previous,previous+period)),
                        "stale or skipped native assisted sensor")
                if stamp in collection:
                    require(collection[stamp]==values, "native sensor changed at same timestamp")
                collection[stamp]=values
            last_fix,last_pressure=s["gnss_sim_ns"],s["pressure_sim_ns"]
        elif k=="pilot":
            offered[row["seq"]]=row["phase"]
        elif k=="spi":
            spi.append((relative(row["start_us"]),imu.pop(row["seq"])))
        elif k=="rc":
            name=offered.pop(row["seq"])
            t=relative(row["start_us"])
            new=name not in phase
            if new:
                require(len(phase)<len(PHASES) and name==PHASES[len(phase)],f"unexpected receiver phase {name}")
                phase[name]=t
            require(next(reversed(phase))==name, "assisted receiver phase regressed")
            if new and name=="reconnect":
                require(previous_rc is not None and t-previous_rc>=120000, "receiver loss lacked physical radio silence")
                last_before_loss=previous_rc
            else:
                require(previous_rc is None or 0<t-previous_rc<100000, "unintended assisted RC dropout")
            previous_rc=t
            c=rc_channels(bytes.fromhex(row["frame"]))
            require(c[:7]==controls(name), f"{name}: physical pilot channels differ from the scripted commands")
            if name not in ("pad","shutdown"):
                require(c[7]==0x5a5 and c[15]!=0,"missing pressure/GNSS in assisted receiver frame")
        elif k=="pwm":
            pwm.append((relative(row["rise_us"]),row["oe_mask"],row["valid_mask"],sum(row["width_us"][:3])))
    require(tuple(phase)==PHASES and not offered and spi and last_before_loss is not None,
            "incomplete assisted command or sensor capture")
    spi_us=[t for t,_ in spi]
    require(spi_us[0]<=phase["arm"] and spi_us[-1]>=phase["disarm-final"],"SPI does not span assisted maneuver")
    phase_sim={p:spi[nearest(spi_us,t)][1] for p,t in phase.items()}
    checks,metrics=trajectory(times,poses,phase_sim)
    # Up to five 50 Hz samples cover radio scheduling/first-frame alignment at phase boundaries.
    durations=(1,1.2,4,8,3,5,3,5,3,5,3,5,3,5,3,5,2,5,3,1,2.5,1)
    checks["scripted_input_durations"]=all(
        abs((phase[b]-phase[a])/1e6-s)<=.10 for a,b,s in zip(PHASES,PHASES[1:],durations)
    ) and .40 <= (phase["reconnect"]-last_before_loss)/1e6 <= .60
    # At most the first retained native sample can predate observer initialization.
    sensor_checks,sensor_metrics=native_truth(dict(zip(times,poses)),gnss,pressure)
    checks.update(sensor_checks)
    metrics.update(sensor_metrics)
    pin_checks,pins=pin_evidence(pwm,phase,last_before_loss)
    checks.update(pin_checks)
    metrics.update(pins=pins,phase_uart_us=phase,phase_sim_ns=phase_sim)
    return checks,metrics


def audit(folder,meta):
    require(meta["source"]=="assisted-script","expected a scripted assisted capture")
    result=realtime_audit.audit(folder,meta)
    with (folder/"events.jsonl").open() as rows:
        checks,metrics=score(map(json.loads,rows),meta["initial"]["time_us"])
    result["checks"].update(checks)
    result["assisted"]=metrics
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture",type=Path)
    folder=parser.parse_args().capture
    report=audit(folder,json.loads((folder/"result.json").read_bytes()))
    print(json.dumps(report,indent=2))
    raise SystemExit(not all(report["checks"].values()))
