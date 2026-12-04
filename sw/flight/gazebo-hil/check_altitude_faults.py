"""Directed CRSF/IMU timing, pressure rejection and two-flight reset regressions."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from check_altitude import ROOT,image_digests,rc_frame


class Stimulus:
    def __init__(self):
        self.rows=[]
        self.count=0
        self.raw=1621200
        self.last_fresh=None

    def send(self,n,*,h=0.,end=None,armed=True,trigger=0.,hold=False,climb=0.,freeze=False,
             imu_every=1,overrides=(),tag=True,accel=2048):
        start=len(self.rows)
        for j in range(n):
            tick=start+j
            height=h if end is None else h+(end-h)*(j+1)/n
            if tick%10==0 and not freeze:
                self.count=(self.count+1)%2048
                self.raw=round(16*(101325-1.225*9.80665*height))
                self.last_fresh=tick
            modify=overrides(tick,self.count) if callable(overrides) else overrides
            if not tag: modify=(*modify,(7,992))
            frame=rc_frame(armed,trigger,hold,climb,self.raw,self.count,modify) if tick%5==0 else "-"
            imu=f"0 0 {accel} 0 0 0" if j%imu_every==0 else "no-imu"
            self.rows.append(f"{imu} {frame}")
        return start

    def play(self,exe):
        proc=subprocess.run([exe],input="\n".join(self.rows)+"\n",capture_output=True,text=True,check=True,
                            env=dict(os.environ,DH_ALT_TRACE="1"))
        pins=[list(map(int,r.split()[2:])) for r in proc.stdout.splitlines()[1:]]
        modes=[list(map(int,r.split())) for r in proc.stderr.splitlines()]
        if not len(modes)==len(pins)==len(self.rows): raise ValueError("incomplete native trace")
        return pins,modes


def established(*,pad=True):
    s=Stimulus()
    s.send(80,armed=False,tag=pad)
    s.send(50)
    s.send(1500,h=0,end=3,trigger=.5)
    s.send(500,h=3,trigger=.5)
    s.send(100,h=3,trigger=.5,hold=True)
    return s


def faults(exe):
    cutoffs=[]
    for spacing in (1,2,3):
        for offset in range(10):
            s=established()
            s.send(100+offset,h=3,hold=True)
            fresh=s.last_fresh
            start=s.send(175,h=3,hold=True,freeze=True,imu_every=spacing)
            pins,modes=s.play(exe)
            if modes[start][2]!=1: raise ValueError("freeze requires prior engaged mode")
            cut=next((t for t in range(start,len(pins)) if not any(pins[t])),None)
            if cut is None or cut-fresh!=150: raise ValueError(f"phase {offset} IMU {spacing}: cutoff {cut} last good {fresh}")
            cutoffs.append((cut-fresh)*2)
    s=established()
    # A late valid return exactly when the supervisor must cut cannot disguise the old interval.
    s.send(100,h=3,hold=True)
    last=s.last_fresh
    s.send(last+150-len(s.rows),h=3,hold=True,freeze=True)
    arrival=s.send(10,h=3,hold=True)
    pins,_=s.play(exe)
    if any(pins[arrival]): raise ValueError("late valid pressure incorrectly rescued the expired hold")

    s=established()
    start=s.send(100,h=3,hold=True)
    for invalid_value in (True,False):
        t=len(s.rows)
        def poison(tick,count):
            if tick!=t: return ()
            changes=[(10,(count+1022)%2048)]
            if invalid_value: changes.extend(((8,0),(9,0)))
            return changes
        s.send(300,h=3,hold=True,overrides=poison)
    low=s.send(100,h=3,hold=False)
    mid=s.send(250,h=3,hold=False,climb=1,overrides=((5,992),))
    pins,modes=s.play(exe)
    if not all(r[2]==1 for r in modes[start:low]): raise ValueError("counter poisoning interrupted valid hold")
    if not all(r[2]==2 for r in modes[mid:]) or modes[mid][3]!=modes[-1][3]:
        raise ValueError("indeterminate CH6 released a pending manual takeover")

    s=established()
    s.send(200,h=3,hold=True,freeze=True)
    fallen=s.send(300,h=0,hold=True)
    s.send(100,h=0,armed=False)
    s.send(100,h=0)
    s.send(1000,h=0,end=1,trigger=.5)
    s.send(300,h=1,trigger=.5)
    s.send(100,h=1,trigger=.5,hold=True)
    pins,modes=s.play(exe)
    if any(any(r) for r in pins[fallen:fallen+300]) or modes[-1][2]!=1 or abs(modes[-1][4]/65536-1)>.12:
        raise ValueError("stationary explicit pad reseed and deliberate second arm failed")

    s=Stimulus()
    # Correct pressure only arrives after takeoff. An armed, temporarily idle trigger
    # cannot establish the missing pad reference and then authorize a hold.
    s.send(80,armed=False,tag=False)
    s.send(100,tag=False)
    s.send(500,h=0,end=1,trigger=.5,tag=False)
    s.send(100,h=1)
    s.send(1000,h=1,end=2,trigger=.5)
    s.send(300,h=2,trigger=.5)
    s.send(100,h=2,trigger=.5,hold=True)
    _,modes=s.play(exe)
    if modes[-1][2]!=4: raise ValueError("in-air low trigger established a false pad datum")
    return dict(cutoff_ms=cutoffs,late_pressure_return="cut",poisoned_counter="rejected",
                middle_switch="takeover pending",second_flight="held at 1 m",airborne_first_datum="rejected")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    out=args.output.resolve();out.relative_to(ROOT/"build");out.mkdir(parents=True,exist_ok=False)
    receipt=image_digests(args.firmware)
    try:
        result=faults(args.firmware.resolve()/"rt-sil")
    except (ValueError,subprocess.SubprocessError) as exc:
        (out/"result.json").write_text(json.dumps(dict(receipt,status="failed",error=str(exc)),indent=2)+"\n")
        raise
    (out/"result.json").write_text(json.dumps(dict(receipt,status="passed",**result),indent=2)+"\n")
    print(json.dumps(result))
