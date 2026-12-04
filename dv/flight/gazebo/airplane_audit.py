"""Grade pilot-controlled bank and pitch against receiver pins and external aircraft motion."""
import argparse
from itertools import groupby
import json
from pathlib import Path
from statistics import median

from assisted_pilot import ARMED, VTOL
from receiver import AssistedDemand
import realtime_audit as common
from vtol_audit import (STEP_NS, WEIGHT_N, native_samples, physical_pins, physical_samples,
                        rear_pin_sequence, recovered_handling, relative_angles)


def cruise(right=0., forward=0.):
    return AssistedDemand(right=right,forward=forward,armed=True,cruise_requested=True)


AIRPLANE = (*VTOL[:5], ("convert",17.,cruise()),
            ("bank-right",3.,cruise(right=.8)), ("center-right",2.,cruise()),
            ("bank-left",3.,cruise(right=-.8)), ("center-left",2.,cruise()),
            ("pull",2.,cruise(forward=-.5)), ("center-after-pull",4.,cruise()),
            ("push",1.5,cruise(forward=.5)), ("center-after-push",4.,cruise()),
            ("return",29.,ARMED))


def span(values):
    return max(values)-min(values)


def control(s):
    # Classify raw packed-channel counts. No script labels or MCU mode flags enter the score.
    def axis(value):
        return -1 if value<912 else 1 if value>1072 else 0
    return axis(s.stick_right),axis(s.stick_forward)


def bank_response(turn,center,sign):
    heading=relative_angles([s.heading_deg for s in turn])
    course=relative_angles([s.track_deg for s in turn])
    steady=center[-250:]     # Final 0.5 s of the 2 s stick release
    bank=median(sign*s.bank_deg for s in turn[-500:])
    heading_change=-sign*heading[-1]
    course_change=-sign*course[-1]
    peak_center_bank=max(abs(s.bank_deg) for s in steady)
    center_heading=span(relative_angles([s.heading_deg for s in steady]))
    center_course=span(relative_angles([s.track_deg for s in steady]))
    checks=dict(bank_and_turn=bank>=10 and heading_change>=8 and course_change>=8,
                release=peak_center_bank<=2 and center_heading<=2 and center_course<=2)
    metrics=dict(signed_bank_deg=bank,signed_heading_change_deg=heading_change,
                 signed_ground_course_change_deg=course_change,centered_abs_bank_deg=peak_center_bank,
                 centered_heading_span_deg=center_heading,centered_course_span_deg=center_course)
    return checks,metrics


def pitch_response(before,demand,center,up):
    # In Gazebo's FLU axes nose up is negative pitch; altitude and climb speed are positive up.
    baseline=before[-250:]
    initial_z=median(s.z for s in baseline)
    initial_pitch=median(s.pitch_deg for s in baseline)
    late=demand[-250:]
    changed_pitch=up*(initial_pitch-median(s.pitch_deg for s in late))
    changed_z=up*(demand[-1].z-initial_z)
    climb=up*median(s.vertical_speed for s in late)
    steady=center[-500:]
    retained=up*(median(s.z for s in steady)-initial_z)
    neutral_speed=max(abs(s.vertical_speed) for s in steady)
    neutral_pitch=span([s.pitch_deg for s in steady])
    checks=dict(signed_pitch=changed_pitch>=2,translated_in_height=changed_z>=.75 and climb>=.4,
                retains_new_height=retained>=.65*max(changed_z,.75),
                releases_to_trim=neutral_speed<=.5 and neutral_pitch<=2 and
                                 abs(median(s.pitch_deg for s in steady)-initial_pitch)<=2.5 and
                                 max(abs(s.bank_deg) for s in steady)<=2)
    metrics=dict(pilot_signed_pitch_change_deg=changed_pitch,pilot_signed_height_change_m=changed_z,
                 pilot_signed_vertical_speed_m_s=climb,retained_height_change_m=retained,
                 neutral_max_abs_vertical_speed_m_s=neutral_speed,neutral_pitch_span_deg=neutral_pitch)
    return checks,metrics


def score(samples):
    samples=list(samples)
    common.require(samples and all(b.stamp-a.stamp==STEP_NS for a,b in zip(samples,samples[1:])),
                   "missing independent Gazebo time step")
    requests=[i for i,s in enumerate(samples) if s.armed and s.request]
    common.require(requests and requests[-1]-requests[0]+1==len(requests),"incomplete wing request")
    start,back=requests[0],requests[-1]+1
    end=next((i for i in range(back,len(samples)) if not samples[i].armed),None)
    common.require(start>=500 and end is not None and end-back>=2000,"incomplete hover or disarm")
    entry=samples[start-500:start]
    forward=samples[start:back]
    returning=samples[back:end]
    groups=[(command,list(points)) for command,points in groupby(forward,key=control)]
    controls=[(0,0),(1,0),(0,0),(-1,0),(0,0),(0,-1),(0,0),(0,1),(0,0)]
    times=[17.,3.,2.,3.,2.,2.,4.,1.5,4.]
    checks=dict(pilot_sequence=([key for key,_ in groups]==controls and
                all(abs(len(points)*.002-sec)<.08 for (_,points),sec in zip(groups,times))))
    metrics={}
    if not checks["pilot_sequence"]:
        return checks,metrics
    phases=[points for _,points in groups]
    checks["pilot_channels"]=all(abs(s.stick_yaw-992)<=2 and abs(s.stick_climb-992)<=2 and
        abs(s.stick_right-(992+655*roll))<=3 and abs(s.stick_forward-(992+410*pitch))<=3
        for (roll,pitch),points in groups for s in points)
    entry_z=median(s.z for s in entry)
    checks["entry_hover"]=entry_z>=3 and all(s.armed and s.live and s.ground_speed()<.5 and
        min(s.pulses[:3])>1000 and max(s.tilt)<5 for s in entry)
    checks["output_continuity"]=all(s.live and min(s.pulses[:2])>1000 for s in forward+returning)
    checks["conversion_height"]=all(abs(s.z-entry_z)<1 for s in phases[0])
    stopped=next((i for i,s in enumerate(phases[0]) if s.pulses[2]==1000),None)
    checks["supported_rear_cutoff"]=(stopped is not None and stopped>=100 and
        all(s.wing_support() for s in phases[0][stopped-100:]) and
        all(s.pulses[2]==1000 for s in phases[0][stopped:]))
    handling=forward[len(phases[0]):]
    checks["wing_flight"]=all(s.wing_support() and min(s.tilt)>=85 and s.pulses[2]==1000 for s in handling)
    checks["airborne_envelope"]=all(2<s.z<18 and s.inclination<35 for s in forward+returning)
    for key,index,sign in (("right",1,1),("left",3,-1)):
        results,metrics[key]=bank_response(phases[index],phases[index+1],sign)
        checks.update({key+"_"+k:v for k,v in results.items()})
    for key,index,up in (("pull",5,1),("push",7,-1)):
        results,metrics[key]=pitch_response(phases[index-1],phases[index],phases[index+1],up)
        checks.update({key+"_"+k:v for k,v in results.items()})
    exit_z=median(s.z for s in phases[-1][-500:])
    restart=next((i for i,s in enumerate(returning) if s.pulses[2]>1000),None)
    checks["supported_return"]=(restart is not None and restart*.002<.5 and
        all(s.wing_support() and min(s.tilt)>70 for s in returning[:restart]) and returning[restart].speed>15)
    checks["return_height"]=all(abs(s.z-exit_z)<1 for s in returning)
    checks["recovered_hover"]=all(s.ground_speed()<.5 and abs(s.z-exit_z)<.2 and
        max(s.tilt)<5 and min(s.pulses[:3])>1000 for s in returning[-500:])
    recovery,metrics["hover_recovery"]=recovered_handling(returning)
    checks.update(recovery)
    metrics.update(entry_height_m=entry_z,return_height_m=exit_z,
                   max_return_height_error_m=max(abs(s.z-exit_z) for s in returning),
                   min_maneuver_airspeed_m_s=min(s.speed for s in handling),
                   min_maneuver_wing_weight=min(s.wing/WEIGHT_N for s in handling))
    return checks,metrics


def score_native(rows):
    return score(native_samples(rows))


def audit(folder,meta):
    result=common.audit(folder,meta)
    radio,times,pins=physical_pins(folder,meta)
    checks,metrics=score(physical_samples(folder,radio,times,pins))
    checks["continuous_rear_stop_at_pins"]=rear_pin_sequence(radio,times,pins)
    checks["continuous_physical_imu"]=result["spi_interburst_us"]["maximum"]<6000
    result["checks"].update(checks)
    result["airplane"]=metrics
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture",type=Path)
    folder=parser.parse_args().capture
    result=audit(folder,json.loads((folder/"result.json").read_bytes()))
    print(json.dumps(result,indent=2))
    raise SystemExit(not all(result["checks"].values()))
