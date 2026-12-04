"""Exercise the native VTOL firmware with external wind or sustained loss of GNSS fixes."""
import argparse
from functools import partial
import hashlib
import json
import math
from pathlib import Path
import statistics
import subprocess

from assisted_pilot import AssistedRadio, VTOL
from check_assisted_sil import collect, verify
from live_plant import LivePlant
from realtime_audit import GNSS_EMPTY, rc_channels, require
from runtime import BUILD, HERE, ROOT, inside
from vtol_audit import native_samples, score


CASES = {"tailwind":2., "headwind":-2., "gnss-loss":0.}
LOSS_SECOND = 34.
HISTORY, RADIO_HISTORY = 30,16


class DeniedFixRadio(AssistedRadio):
    """Starting in established cruise, issue explicit no-fix on every receiver frame."""
    def sample_pilot(self, seconds, state):
        self.denied = seconds >= LOSS_SECOND
        return super().sample_pilot(seconds,state)

    def measure_fix(self,state):
        if self.denied:
            self.gnss_word = GNSS_EMPTY
        else:
            super().measure_fix(state)


def is_hover(samples, target):
    return len(samples)>=500 and all(s.live and min(s.pulses[:3])>1000 and max(s.tilt)<5 and
                                     s.ground_speed()<.5 and abs(s.z-target)<.20 for s in samples)


def loss_checks(rows, samples, start, end, target):
    loss = next(i for i,r in enumerate(rows) if i*.002>=LOSS_SECOND and r["radio"])
    require(start+500<loss<end-11000, "missing healthy cruise before loss or time for recovery")
    before=samples[loss-500:loss]
    affected=samples[loss:end]
    later=affected[11000:]
    transmitted=[rc_channels(bytes.fromhex(r["radio"])) for r in rows[loss:end] if r["radio"]]
    ever_healthy=any(rc_channels(bytes.fromhex(r["radio"]))[15] for r in rows[loss-500:loss] if r["radio"])
    first=next((i for i,s in enumerate(affected) if s.pulses[2]>1000),None)
    checks=dict(wingborne_at_loss=all(s.wing_support() and s.pulses[2]==1000 and min(s.tilt)>85 for s in before),
                sustained_loss_on_receiver=ever_healthy and len(transmitted)>=1100 and
                    all(tuple(c[11:16])==GNSS_EMPTY for c in transmitted),
                request_held_during_fault=all(s.armed and s.request for s in affected[:4000]),
                immediate_rear_restoration=first is not None and first*.002<.5,
                recovered_lifting_motors=all(max(s.tilt)<5 and min(s.pulses[:3])>1000 and
                                              s.inclination<12 for s in later),
                held_altitude=all(abs(s.z-target)<1 for s in affected))
    metrics=dict(outcome="return after GNSS loss",loss_height_m=samples[loss].z,
                 rear_restart_s=None if first is None else first*.002,
                 height_range_m=[min(s.z for s in affected),max(s.z for s in affected)],
                 max_late_inclination_deg=max(s.inclination for s in later),
                 max_late_tilt_deg=max(max(s.tilt) for s in later),
                 max_late_groundspeed_m_s=max(s.ground_speed() for s in later))
    return checks,metrics


def evaluate(rows,case):
    samples=list(native_samples(rows))
    demand=[i for i,s in enumerate(samples) if s.armed and s.request]
    require(demand and demand[-1]-demand[0]+1==len(demand), "missing continuous forward switch request")
    start,back=demand[0],demand[-1]+1
    end=next(i for i in range(back,len(samples)) if not samples[i].armed)
    require(start>=500 and back-start>=1500 and end-back>=1500,"incomplete sortie")
    before=samples[start-500:start]
    target=statistics.median(s.z for s in before)
    flight=samples[start:end]
    wind=(CASES[case],0.,0.)
    # Air-relative speed comes from the plugin, world velocity from independent odometry.
    air_error=max(abs(r["airspeed_m_s"]-math.dist(r["linear_velocity"],wind)) for r in rows[start:end])
    common=dict(actual_wind_observed=air_error<.05, entry_hover=target>=3 and is_hover(before,target),
                continuous_outputs=all(s.live and min(s.pulses[:2])>1000 for s in flight))
    if case=="gnss-loss":
        checks,metrics=loss_checks(rows,samples,start,end,target)
    else:
        checks,metrics=score(samples,steering=True)
        metrics["outcome"]="wing-borne conversion" if all(checks.values()) else "failed conversion"
        # A denied conversion may instead settle back into pressure-supported
        # hover while Y is still high. It never earns the wing-borne result.
        if not checks["wing_borne_dwell"] and is_hover(samples[back-1500:back],target):
            metrics["attempt_checks"]=checks
            powered_hover=is_hover(samples[end-1500:end],target)
            forward=samples[start:back]
            stops=[i for i,s in enumerate(forward) if s.pulses[2]==1000]
            supported=all(i>=100 and all(s.wing_support() for s in forward[i-100:i+1]) for i in
                          (i for i in stops if i==0 or forward[i-1].pulses[2]!=1000))
            checks=dict(hovered_before_second_request=True,hovered_after_second_request=powered_hover,
                        altitude_and_attitude=all(abs(s.z-target)<1 and s.inclination<25 for s in flight),
                        rear_off_only_with_wing_support=supported and all(forward[i].wing_support() for i in stops))
            metrics["outcome"]="conversion declined or aborted"
    checks.update(common)
    metrics.update(entry_height_m=target,wind_enu_m_s=wind,wind_speed_residual_max_m_s=air_error)
    return checks,metrics


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--firmware",required=True,type=Path,help="native-capable VTOL build directory")
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--case",required=True,choices=CASES)
    p.add_argument("--history-samples",type=int,choices=(30,40),default=HISTORY,
                   help="IMU input age in 2 ms samples; receiver age stays at 32 ms")
    p.add_argument("--guest-token",type=int,help=argparse.SUPPRESS)
    args=p.parse_args()
    folder=args.output.resolve()
    folder.relative_to(BUILD)
    build=args.firmware.resolve()
    exe=build/"rt-sil"
    flash=build/"board-app/slot-a.flash"
    expected=json.loads((build/"board-app/expected.json").read_bytes())
    require(expected["profile"]=="gazebo-realtime-vtol500" and expected["sha256"]==digest(flash),
            "wrong firmware profile or flash digest")
    if args.guest_token is not None:
        radio=(DeniedFixRadio if args.case=="gnss-loss" else AssistedRadio)(scenario=VTOL,vtol=True)
        collect(folder,exe,args.guest_token,history_samples=args.history_samples,radio_history=RADIO_HISTORY,
                vtol=True,receiver=radio)
        return verify(folder,exe,history_samples=args.history_samples,radio_history=RADIO_HISTORY,vtol=True,
                      scorer=partial(evaluate,case=args.case))
    folder.mkdir(parents=True,exist_ok=False)
    sources=("check_vtol_adverse.py","check_assisted_sil.py","vtol_audit.py","assisted_pilot.py","altitude_pilot.py",
             "receiver.py","realtime_audit.py","live_link.hh","live_plant.py","stallion_system.cc",
             "stallion_forces.hh","stallion.sdf","environment.json")
    receipt=dict(case=args.case,commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
                 native_sha256=digest(exe), flash_sha256=digest(flash), loss_second=LOSS_SECOND,
                 history_samples=args.history_samples,radio_history_samples=RADIO_HISTORY,
                 sources={n:digest(HERE/n) for n in sources})
    (folder/"inputs.json").write_text(json.dumps(receipt,indent=2)+"\n")
    plant=LivePlant(folder,gui=False,navigation=True)
    try:
        plant.start_server(publish_port=False)
        rt=plant.runtime
        if CASES[args.case]:
            wind=rt.execute("gz","service","-s","/stallion/wind","--reqtype","gz.msgs.Vector3d",
                            "--reptype","gz.msgs.Boolean","--timeout","15000","--req",
                            f"x: {CASES[args.case]} y: 0 z: 0",capture_output=True,text=True)
            require("true" in wind.stdout,"wind setting not acknowledged")
        rt.execute("python3","-B",inside(Path(__file__)),"--output",inside(folder),"--firmware",inside(build),
                   "--case",args.case,"--history-samples",str(args.history_samples),"--guest-token",str(plant.token))
        return True
    finally:
        plant.close()


if __name__=="__main__":
    raise SystemExit(not main())
