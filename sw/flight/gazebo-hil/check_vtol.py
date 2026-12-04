"""Drive the optional conversion firmware through its external IMU and receiver inputs."""
import argparse
import json
from pathlib import Path
import subprocess

from check_altitude import ROOT, image_digests, rc_frame


class Encounter:
    def __init__(self, button_events=False):
        self.rows = []
        self.east = 0.
        self.fix = [1024]*4+[0]
        self.z = 0.
        self.pressure = round(16*101325)
        self.button_events = button_events

    def hold(self, seconds, *, request=False, armed=True, climb=0., to_height=None,
             speed=0., good_fix=True, radio=True,roll_rate_counts=0):
        start = len(self.rows)
        ticks = round(seconds*500)
        initial = self.z
        for j in range(ticks):
            k = start+j
            self.east += speed*.002
            if to_height is not None:
                self.z = initial+(to_height-initial)*(j+1)/ticks
            if k%10==0:
                self.pressure = round(16*101325*(1-2.25577e-5*self.z)**5.25588)
            if k%50==0:
                self.fix = [round(1024+self.east),1024,round(1024+speed/.025),1024,
                            1+(k//50)%2047]
            words = self.fix if good_fix else [1024]*4+[0]
            frame = rc_frame(armed,0,True,climb,self.pressure,k//10,
                             [(2,1811 if request else 172),(5,1760 if self.button_events else 1811),
                              (7,0x5a6),*enumerate(words,11)])
            self.rows.append(f"0 0 2048 {roll_rate_counts} 0 0 "+(frame if radio and k%5==0 else "-"))
        return slice(start,start+ticks)

    def play(self, exe):
        run = subprocess.run([exe], input="\n".join(self.rows)+"\n", text=True,
                             capture_output=True, check=True)
        pins = [list(map(int,l.split()[2:])) for l in run.stdout.splitlines()[1:]]
        if len(pins)!=len(self.rows) or any(len(x)!=9 for x in pins):
            raise ValueError("incomplete native actuator history")
        return pins


def check(exe, loss):
    trial = Encounter()
    trial.hold(.25,armed=False)
    initial = trial.hold(.20,request=True)
    trial.hold(.22,armed=False)
    trial.hold(.22)
    trial.hold(.20,climb=.8)
    early = trial.hold(6.2,climb=.8,to_height=4.8,request=True)
    rejected = trial.hold(.50,request=True)
    trial.hold(.15)
    trial.hold(.15,roll_rate_counts=800)
    turning=trial.hold(.45,request=True,roll_rate_counts=800)
    trial.hold(.12)
    banked=trial.hold(.16,request=True)
    trial.hold(.60,roll_rate_counts=-800)
    trial.hold(.25)
    outbound = trial.hold(.42,request=True)
    # Keep the source altitude, identity, pressure and CRC valid throughout.
    # Only the next real GNSS observations change speed.
    underspeed = trial.hold(.55,request=True,speed=18)
    faster = trial.hold(.8,request=True,speed=22)
    if loss:
        returned = trial.hold(.55,request=True,speed=22,good_fix=False)
        blind = trial.hold(17.,request=True,good_fix=False)
        locked = trial.hold(.45,request=True)
    else:
        returned = trial.hold(.35,speed=22)
        locked = trial.hold(.45,request=True,speed=22)
    off = trial.hold(.20,armed=False)
    pins = trial.play(exe)
    if any(any(p) for p in pins[initial]):
        raise ValueError("forward request permitted arming")
    if any(p[3]>1005 or p[4]<1995 for p in pins[early]+pins[rejected]):
        raise ValueError("early Y or later increasing altitude started conversion")
    if any(p[3]>1060 and p[4]<1940 for p in pins[turning]+pins[banked]):
        raise ValueError("initial Y admitted an unsettled or banked aircraft")
    if max(p[3] for p in pins[outbound])<1080:
        raise ValueError("fresh Y above gate did not change both pod angles")
    if any(p[2]<=1000 for p in pins[underspeed]):
        raise ValueError("under-speed GNSS permitted rear stop")
    stopped = next((i for i,p in enumerate(pins[faster]) if p[2]==1000),None)
    if stopped is None or stopped<135 or not all(p[2]==1000 for p in pins[faster][-60:]):
        raise ValueError(f"credible forward-speed dwell/rear cutoff failed, tick {stopped}")
    if min(p[2] for p in pins[returned][-100:]+pins[locked])<=1000:
        raise ValueError("failure to restore aft thrust or held-high restarted conversion")
    if loss and not all(p[2]>1120 and p[3]<=1005 and p[4]>=1995 for p in pins[blind][-250:]):
        raise ValueError("prolonged missing GNSS failed to restore vertical lifting geometry")
    if any(any(p) for p in pins[off][10:]):
        raise ValueError("B failed to disable the outputs")
    return dict(first_idle_after_speed_change_ms=2*stopped,
                smallest_return_motor_us=min(p[2] for p in pins[returned][-100:]))


def check_buttons(exe, action):
    trial = Encounter(button_events=True)
    trial.hold(.25,armed=False)
    trial.hold(.25)
    trial.hold(2.,climb=.8,to_height=1.8)
    early = trial.hold(4.,climb=.8,to_height=5.2,request=True)
    held = trial.hold(1.5,request=True)
    accepted = trial.hold(.45)
    trial.hold(.10,request=True)  # stop conversion before the front pods are fully forward
    trial.hold(.10)              # press again just before the return settles
    if action == "cancel":
        final = trial.hold(2.4,request=True)
    elif action == "lost_fix":
        trial.hold(.6,good_fix=False)
        final = trial.hold(2.4)
    else:
        final = trial.hold(2.4)
    pins = trial.play(exe)
    if any(p[3]>1005 or p[4]<1995 for p in pins[early]+pins[held]):
        raise ValueError("a rejected low-altitude Y remained armed")
    if max(p[3] for p in pins[accepted])<1080:
        raise ValueError("next press after a declined Y did not enter conversion")
    end = pins[final][-100:]
    if action == "retry" and min(p[3] for p in end)<1150:
        raise ValueError("press at the end of a return was lost")
    if action != "retry" and max(p[3] for p in end)>1005:
        raise ValueError("cancelled or stale Y restarted conversion")
    return {"second_press_front_peak_us":max(p[3] for p in pins[accepted]),
            "last_front_us":end[-1][3]}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--firmware",required=True,type=Path)
    p.add_argument("--output",required=True,type=Path)
    args=p.parse_args()
    args.output.resolve().relative_to(ROOT/"build")
    args.output.mkdir(exist_ok=False,parents=True)
    result=image_digests(args.firmware)
    try:
        for loss in (False,True):
            result["lost_fix" if loss else "pilot_cancel"]=check(args.firmware.resolve()/"rt-sil",loss)
        for action in ("retry","cancel","lost_fix"):
            result["button_"+action]=check_buttons(args.firmware.resolve()/"rt-sil",action)
        result["status"]="passed"
        print(json.dumps(result))
    except ValueError as err:
        result.update(status="failed",error=str(err))
        raise
    finally:
        (args.output/"result.json").write_text(json.dumps(result,indent=2)+"\n")
