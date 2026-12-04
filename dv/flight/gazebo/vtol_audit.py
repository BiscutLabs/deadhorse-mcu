"""Check a complete Y-commanded conversion against external Gazebo loads and actuator pins."""
import argparse
from bisect import bisect_right
from dataclasses import dataclass
import json
import math
from pathlib import Path
import statistics
from itertools import groupby

import realtime_audit as common
from stream_link import observation


WEIGHT_N = 2.5 * 9.80665
STEP_NS = 2_000_000


@dataclass(frozen=True)
class Sample:
    stamp: int
    z: float
    speed: float
    forward: float
    vertical_speed: float
    inclination: float
    tilt: tuple
    wing: float
    pulses: tuple
    armed: bool
    request: bool
    live: bool
    stick_right: int = 992
    heading_deg: float = 0.
    track_deg: float = 0.
    bank_deg: float = 0.
    xy: tuple = (0.,0.)
    horizontal_speed: float = 0.
    pitch_deg: float = 0.
    stick_forward: int = 992
    stick_yaw: int = 992
    stick_climb: int = 992

    def wing_support(self):
        return self.speed > 15 and self.forward > 0 and self.wing > .75 * WEIGHT_N

    def ground_speed(self):
        return math.hypot(self.horizontal_speed,self.vertical_speed)


def sample(stamp, pos, velocity, quat, tilt, speed, wing, pulses, ch, live):
    common.require(len(pulses) == 9 and len(tilt) == 2, "missing actuator or hinge")
    numbers = [*pos, *velocity, *quat, *tilt, speed, wing, *pulses]
    common.require(all(math.isfinite(n) for n in numbers), "nonfinite flight observation")
    w, x, y, z = quat
    common.require(abs(sum(k*k for k in quat)-1) < .001, "invalid Gazebo attitude")
    # Airframe forward unit vector, projected onto the horizontal ground plane.
    forward = (1-2*(y*y+z*z))*velocity[0] + 2*(x*y+w*z)*velocity[1]
    inclination = math.degrees(math.acos(max(-1.,min(1.,1-2*(x*x+y*y)))))
    heading = math.degrees(math.atan2(2*(x*y+w*z),1-2*(y*y+z*z)))
    track = math.degrees(math.atan2(velocity[1],velocity[0]))
    bank = math.degrees(math.atan2(2*(w*x+y*z),1-2*(x*x+y*y)))
    pitch = math.degrees(math.asin(max(-1.,min(1.,2*(w*y-z*x)))))
    return Sample(stamp, pos[2], speed, forward, velocity[2], inclination,
                  tuple(map(math.degrees, tilt)), wing, tuple(pulses),
                  bool(ch and ch[4] > 1400), bool(ch and ch[2] > 1400), live,
                  ch[0] if ch else 992,heading,track,bank,
                  tuple(pos[:2]),math.hypot(*velocity[:2]),pitch,
                  ch[1] if ch else 992,ch[3] if ch else 992,ch[6] if ch else 992)


def relative_angles(angles):
    path=[0.]
    for a,b in zip(angles,angles[1:]):
        path.append(path[-1]+(b-a+180)%360-180)
    return path


def steering_checks(forward):
    """Use independent ENU yaw and velocity course; both must turn toward the received stick."""
    def direction(s):
        if 912<=s.stick_right<=1072:
            return 0
        return 1 if s.stick_right>1072 else -1
    segments=[(mode,list(samples)) for mode,samples in groupby(forward,key=direction)]
    checks=dict(cruise_steering_sequence=[k for k,_ in segments]==[0,1,0,-1,0])
    metrics={}
    if not checks["cruise_steering_sequence"]:
        return checks,metrics
    for i,label in ((1,"right"),(3,"left")):
        sign,turn=segments[i]
        hold=segments[i+1][1]
        # Two 50 Hz radio epochs of allowance on each edge, measured in the independent plant clock.
        checks[label+"_receiver_demand"]=(abs(len(turn)*.002-4)<=.08 and len(hold)*.002>=2.90 and
                                          all(abs(s.stick_right-992)>=635 for s in turn))
        if len(hold)<500 or len(turn)<2:
            return checks,metrics
        heading=relative_angles([s.heading_deg for s in turn])
        track=relative_angles([s.track_deg for s in turn])
        bank=statistics.median(sign*s.bank_deg for s in turn[len(turn)//2:])
        stable=hold[-500:]
        held_heading=relative_angles([s.heading_deg for s in stable])
        held_track=relative_angles([s.track_deg for s in stable])
        bank_error=max(abs(s.bank_deg) for s in stable)
        heading_span=max(held_heading)-min(held_heading)
        track_span=max(held_track)-min(held_track)
        # Body FLU right bank is positive; an ENU right turn decreases ground course and yaw.
        checks[label+"_bank_and_turn"]=(-sign*heading[-1]>=6 and -sign*track[-1]>=4 and bank>=2.5)
        checks[label+"_release_holds_heading"]=(bank_error<=2 and heading_span<=2 and track_span<=2)
        checks[label+"_remains_wing_borne"]=all(s.wing_support() and min(s.tilt)>=85 and
                                                s.pulses[2]==1000 for s in turn+hold)
        metrics[label]=dict(heading_change_deg=heading[-1],track_change_deg=track[-1],
                            median_signed_bank_deg=bank, settled_abs_bank_deg=bank_error,
                            settled_heading_span_deg=heading_span,settled_track_span_deg=track_span)
    return checks,metrics


def recovered_handling(returning):
    """Begin at the first measured stop after the pilot requests hover, including transient rebound."""
    consecutive=0
    for i,s in enumerate(returning):
        consecutive=consecutive+1 if s.horizontal_speed<.5 else 0
        if consecutive==250:  # 0.5 s at the independently checked 500 Hz observation rate
            break
    else:
        return dict(timely_recovery=False),dict(low_speed_onset_s=None)
    onset=i+1-consecutive
    early=returning[onset:onset+1500]
    stable=returning[onset+1500:]
    elapsed=onset*STEP_NS/1e9
    # At 22 m/s and nominal 1.6 m/s² deceleration, a normal stop takes 13.75 s.
    checks=dict(timely_recovery=elapsed<=17, complete_settled_recovery=len(stable)>=1000)
    metrics=dict(low_speed_onset_s=elapsed,settled_observations=len(stable))
    if not stable:
        return checks,metrics
    def excursion(points):
        return max(math.dist(p.xy,points[0].xy) for p in points)
    early_speed=max(p.horizontal_speed for p in early)
    early_travel=excursion(early)
    stable_speed=max(p.horizontal_speed for p in stable)
    stable_travel=excursion(stable)
    roll=max(p.bank_deg for p in stable)-min(p.bank_deg for p in stable)
    pitch=max(p.pitch_deg for p in stable)-min(p.pitch_deg for p in stable)
    checks.update(bounded_braking_rebound=early_speed<=.75 and early_travel<=1,
                  recovered_position_hold=stable_speed<=.25 and stable_travel<=.25,
                  recovered_attitude_ringdown=roll<=2 and pitch<=2)
    metrics.update(early_peak_speed_m_s=early_speed,early_excursion_m=early_travel,
                   settled_peak_speed_m_s=stable_speed,settled_excursion_m=stable_travel,
                   settled_roll_pp_deg=roll,settled_pitch_pp_deg=pitch)
    return checks,metrics


def score(samples, *, steering=False):
    samples = list(samples)
    common.require(samples and all(b.stamp-a.stamp == STEP_NS for a,b in zip(samples,samples[1:])),
                   "missing Gazebo time step")
    demand = [i for i,s in enumerate(samples) if s.armed and s.request]
    common.require(demand and demand[0] > 0 and demand[-1]+1 < len(samples) and
                   demand[-1]-demand[0]+1 == len(demand), "need one uninterrupted switch request")
    start, back = demand[0], demand[-1]+1
    end = next((i for i in range(back,len(samples)) if not samples[i].armed), None)
    common.require(end is not None and end>back, "missing armed back-transition or final disarm")
    before = samples[max(0,start-500):start]
    forward = samples[start:back]
    returning = samples[back:end]
    common.require(len(before)==500 and len(forward)>=1500 and len(returning)>=500,
                   "insufficient entry, fixed-wing or recovered hover coverage")
    z = statistics.median(s.z for s in before)
    cruise, hover = forward[-1500:], returning[-500:]
    sortie = forward + returning
    first_stop = next((i for i,s in enumerate(forward) if s.pulses[2] == 1000), None)
    restart = next((i for i,s in enumerate(returning) if s.pulses[2] > 1000), None)
    entry = (all(s.armed and s.live and max(s.tilt) < 5 and s.ground_speed() < .5 and
                 min(s.pulses[:3])>1000 for s in before) and z>=3)
    # Test continuously from first rear stop until the pilot requests hover.
    # An early cutoff followed by a plausible final steady state must fail.
    supported = (first_stop is not None and first_stop>=100 and
                 all(s.wing_support() for s in forward[first_stop-100:]) and
                 all(s.pulses[2] == 1000 for s in forward[first_stop:]))
    recovered = all(max(s.tilt)<5 and s.ground_speed()<.5 and abs(s.z-z)<.20 and
                    min(s.pulses[:3])>1000 for s in hover)
    checks = dict(entry_hover=entry,
                  intended_airborne_output_continuity=all(s.live and min(s.pulses[:2])>1000 for s in sortie),
                  altitude_and_attitude=all(abs(s.z-z)<1 and s.inclination<25 for s in sortie),
                  rear_stop_after_wing_support=supported,
                  wing_borne_dwell=all(s.wing_support() and min(s.tilt)>=85 and
                                       s.pulses[2]==1000 for s in cruise),
                  rear_restored_before_hover=(restart is not None and
                      all(s.wing_support() and min(s.tilt)>70 for s in returning[:restart]) and
                      returning[restart].speed> .5),
                  recovered_hover=recovered)
    metrics = dict(entry_height_m=z, entry_time_s=samples[start].stamp/1e9,
                   return_time_s=samples[back].stamp/1e9,
                   max_height_error_m=max(abs(s.z-z) for s in sortie),
                   height_range_m=[min(s.z for s in sortie),max(s.z for s in sortie)],
                   peak_inclination_deg=max(s.inclination for s in sortie),
                   cruise_min_airspeed_m_s=min(s.speed for s in cruise),
                   cruise_min_wing_weight_fraction=min(s.wing/WEIGHT_N for s in cruise),
                   cruise_min_actual_tilt_deg=min(min(s.tilt) for s in cruise),
                   cruise_rear_range_us=[min(s.pulses[2] for s in cruise),max(s.pulses[2] for s in cruise)],
                   first_rear_stop_s=None if first_stop is None else first_stop*STEP_NS/1e9,
                   rear_restart_after_request_s=None if restart is None else restart*STEP_NS/1e9,
                   recovered_max_speed_m_s=max(s.ground_speed() for s in hover),
                   recovered_max_height_error_m=max(abs(s.z-z) for s in hover))
    if first_stop is not None:
        cutoff = forward[first_stop]
        metrics["rear_stop_observation"] = dict(airspeed_m_s=cutoff.speed, height_m=cutoff.z,
                                                hinge_deg=cutoff.tilt,
                                                wing_weight_fraction=cutoff.wing/WEIGHT_N)
    if steering:
        pilot_checks,metrics["steering"]=steering_checks(forward)
        checks.update(pilot_checks)
    recovery_checks,metrics["hover_recovery"]=recovered_handling(returning)
    checks.update(recovery_checks)
    return checks, metrics


def native_samples(rows):
    channels = None
    published = {0: [0]*9}
    for index,r in enumerate(rows):
        if r["radio"]:
            channels = common.rc_channels(bytes.fromhex(r["radio"]))
        common.require(published.get(r["applied_seq"]) == r["applied"], "changed native actuator echo")
        if index%2==0:
            published[index//2+1] = r["pwm"]
        yield sample(r["sim_ns"],r["position"],r["linear_velocity"],r["q"],r["tilt_rad"],
                     r["airspeed_m_s"],r["wing_vertical_force_N"],r["applied"],channels,
                     bool(r["oe"] and not r["stale"]))


def score_native(rows, *, steering=True):
    return score(native_samples(rows),steering=steering)


def physical_pins(folder, meta):
    radio, uart_time, pins = [], [], {}
    epoch = meta["initial"]["time_us"]
    for _, packet in common.packets(folder/"uart.wire", b"R", meta["session"]):
        r = observation(packet)
        if r["kind"]=="rc":
            uart_time.append(((r["start_us"]-epoch)&0xffffffff)+620)
            radio.append(common.rc_channels(bytes.fromhex(r["frame"])))
        elif r["kind"]=="pwm":
            pins[r["seq"]]=((r["rise_us"]-epoch)&0xffffffff,r["width_us"],r["oe_mask"],r["valid_mask"])
    common.require(radio and uart_time == sorted(uart_time) and pins, "missing receiver or PWM sequence")
    return radio,uart_time,pins


def rear_pin_sequence(radio, uart_time, pins):
    """Include publications that arrived too close together for a Gazebo echo."""
    high=[i for i,c in enumerate(radio) if c[4]>1400 and c[2]>1400]
    common.require(high and high[-1]+1<len(radio) and len(high)==high[-1]-high[0]+1,
                   "incomplete physical forward request")
    start,end=uart_time[high[0]],uart_time[high[-1]+1]
    captures=[(t,us[2],oe,valid) for t,us,oe,valid in pins.values() if start<=t<end]
    common.require(captures and captures[0][0]-start<8000 and end-captures[-1][0]<8000 and
                   all(0<b[0]-a[0]<8000 for a,b in zip(captures,captures[1:])),
                   "physical PWM coverage gap during conversion")
    stopped=next((i for i,(_,rear,_,_) in enumerate(captures) if rear==1000),None)
    return (stopped is not None and captures[stopped][0]<=end-3_000_000 and
            all(oe==valid==511 for _,_,oe,valid in captures) and
            all(rear==1000 for _,rear,_,_ in captures[stopped:]))


def physical_samples(folder, radio, uart_time, pins):
    with (folder/"events.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            if row["kind"]!="plant":
                continue
            s = row["state"]
            echo = s["applied_pwm_seq"]
            channels, enabled = None, False
            if echo:
                stamp, widths, oe, valid = pins[echo]
                index = bisect_right(uart_time,stamp)-1
                if index>=0:
                    channels = radio[index]
                enabled = oe == valid == 511 and not s["link_stale"] and index>=0 and stamp-uart_time[index]<100000
                common.require(widths==s["pwm_us"] and bool(oe)==s["output_enabled"],"physical PWM echo mismatch")
            yield sample(s["sim_ns"],s["position"],s["linear_velocity"],s["quaternion_wxyz"],s["tilt_rad"],
                         s["airspeed_m_s"],s["wing_vertical_force_N"],s["pwm_us"],channels,enabled)


def audit(folder, meta, *, steering=True):
    result = common.audit(folder,meta)
    radio,uart_time,pins=physical_pins(folder,meta)
    checks,metrics = score(physical_samples(folder,radio,uart_time,pins),steering=steering)
    checks["continuous_rear_stop_at_pins"]=rear_pin_sequence(radio,uart_time,pins)
    checks["continuous_physical_imu"]=result["spi_interburst_us"]["maximum"]<6000
    result["checks"].update(checks)
    result["vtol"]=metrics
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture",type=Path)
    parser.add_argument("--straight",action="store_true",help="audit a historical straight conversion without qualifying steering")
    args = parser.parse_args()
    result = audit(args.capture,json.loads((args.capture/"result.json").read_bytes()),steering=not args.straight)
    print(json.dumps(result,indent=2))
    raise SystemExit(not all(result["checks"].values()))
