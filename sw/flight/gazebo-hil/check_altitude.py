"""Exercise the bench MCU executable with an independent SI vertical point-mass/pressure model."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess

ROOT=Path(__file__).resolve().parents[3]
DT=.002
G=9.80665


def image_digests(firmware):
    return {name:hashlib.sha256((firmware/path).read_bytes()).hexdigest() for name,path in
            (("native_sha256","rt-sil"),("flash_sha256","board-app/slot-a.flash"))}


def rc_frame(armed,throttle,hold,stick,pa,sequence,overrides=()):
    channels=[992]*16
    channels[2]=round(172+1639*throttle)
    channels[4:11]=[1811 if armed else 172,1811 if hold else 172,round(992+819*stick),
                     0x5a5,pa%2048,pa//2048,sequence%2048]
    for index,value in overrides:
        channels[index]=value
    packed=sum(x<<(i*11) for i,x in enumerate(channels))
    body=b"\x16"+packed.to_bytes(22,"little")
    rem=int.from_bytes(body+b"\0","big")
    while rem.bit_length()>8:
        rem ^= 0x1d5<<(rem.bit_length()-9)
    return (b"\xc8\x18"+body+bytes([rem])).hex()


def run(exe,folder,name,*,mass=2.5,inverted=False):
    h=v=acc=thrust=0.
    # Eight-bit/eleven-bit wrapping, tag, and pressure encoding are applied independently.
    sequence=2040
    pa=round(101325*16)
    with ExitStack() as files:
        trace=files.enter_context((folder/(name+".mcu")).open("w"))
        child=files.enter_context(subprocess.Popen([exe],text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                            stderr=trace,env={**os.environ,"DH_ALT_TRACE":"1"},bufsize=1))
        if child.stdout.readline().strip()!="READY": raise RuntimeError("missing firmware greeting")
        rows=[]
        def tick(throttle,mode,stick=0,armed=True,freeze=False,pressure_step=0.,gust=0.):
            nonlocal h,v,acc,thrust,sequence,pa
            n=len(rows)
            if n%10==0 and not freeze:
                sequence+=1
                sensed=(-h if inverted else h)+pressure_step
                pa=round(16*101325*(1-2.25577e-5*sensed)**5.25588)
            frame=rc_frame(armed,throttle,mode,stick,pa,sequence) if n%5==0 else "-"
            child.stdin.write(f"0 0 {round(2048*(1+acc/G))} 0 0 0 {frame}\n")
            child.stdin.flush()
            values=child.stdout.readline().split()
            if values[:2]!=["PWM",str(n)]: raise RuntimeError(f"missing PWM {n}: {values}")
            widths=list(map(int,values[2:]))
            force=sum(max(0,p-1000)*.025 for p in widths[:3]) if any(widths) else 0.
            thrust+=(force-thrust)*(1-math.exp(-DT/.040))
            acc=(thrust-.12*v*abs(v))/mass-G+gust
            if h<=0 and v<=0 and acc<0: acc=v=0.
            h=max(0.,h+v*DT+.5*acc*DT*DT)
            v+=acc*DT
            rows.append((h,v,*widths))
        for _ in range(80): tick(0,False,armed=False)
        for _ in range(30): tick(0,False)
        # A deliberate high request on the pad is rejected; keeping it high through lift-off cannot engage.
        for _ in range(30): tick(0,True)
        while h<2.0 and len(rows)<4000: tick(.68,True)
        if h<2.: raise ValueError("manual takeoff failed")
        # Pilot brakes and stabilizes near 3 m manually. This loop commands the trigger only.
        for _ in range(1800):
            throttle=max(.15,min(.82,(mass/2.5)*(.5+.14*(3-h)-.24*v)))
            tick(throttle,False)
        entry=len(rows)
        for _ in range(30): tick(mass/2.5*.5,True)
        for i in range(16500): tick(0,True)
        calm_end=len(rows)
        # A bounded pressure spike and a brief independent vertical force disturbance.
        for i in range(800): tick(0,True,pressure_step=3. if i<10 else 0.,gust=2.5 if 200<=i<260 else 0.)
        climb=len(rows)
        for _ in range(1500): tick(0,True,.7)
        for _ in range(2200): tick(0,True)
        descended=len(rows)
        for _ in range(1500): tick(0,True,-.7)
        for _ in range(2200): tick(0,True)
        unmatched=len(rows)
        for _ in range(80): tick(0,False)
        matched=len(rows)
        for _ in range(80): tick(mass/2.5*.5,False)
        for _ in range(40): tick(mass/2.5*.5,True)
        loss=len(rows)
        for _ in range(200): tick(0,True,freeze=True)
        for _ in range(40): tick(0,True)
        child.stdin.close()
        if child.wait(timeout=3): raise ValueError("firmware halted")
    state=[list(map(int,row.split())) for row in (folder/(name+".mcu")).read_text().splitlines()]
    if len(state)!=len(rows): raise ValueError("missing MCU samples")
    target=rows[entry][0]
    calm=[abs(r[0]-target) for r in rows[entry+1500:calm_end]]
    frac=sum(err<=.25 for err in calm)/len(calm)
    rise=rows[descended][0]-rows[climb][0]
    fall=rows[unmatched][0]-rows[descended][0]
    # Before the valid entry, high is never accepted, even as the aircraft passes .35 m.
    acquired=next((i for i in range(entry,entry+30) if state[i][2]==1),None)
    cutoff=next((i for i in range(loss,loss+200) if not any(rows[i][2:])),None)
    last_pressure_tick=10*((loss-1)//10)
    pressure_age_ms=(cutoff-last_pressure_tick)*2 if cutoff is not None else None
    ramp=[abs(rows[i][2]-rows[i-1][2]) for i in range(entry,entry+30)]
    checks=dict(pad_rejection=any(s[2]==4 for s in state[:entry]) and all(s[2]!=1 for s in state[:entry]),
                entry=acquired is not None and max(ramp)<=12,
                calm_true_height=frac>=.95,trigger_zero=all(r[2]>1100 for r in rows[entry+40:calm_end]),
                spike_and_gust=abs(rows[climb][0]-target)<.25 and all(s[2]==1 for s in state[calm_end:climb]),
                rate_signs=rise>1.3 and fall< -1.3,
                unmatched_keeps_thrust=state[matched-1][2]==2 and rows[matched-1][2]>1100,
                matched_manual=state[matched+70][2]==0,
                stale_coasts=any(s[2]==3 for s in state[loss:loss+120]),
                stale_cuts=pressure_age_ms is not None and 300<=pressure_age_ms<=310 and
                           all(not any(r[2:]) for r in rows[loss+165:]))
    return dict(checks=checks,entry_m=target,fraction_within_25cm=frac,calm_max_m=max(calm),
                median_error_m=statistics.median(calm),climb_m=rise,descent_m=fall,
                cutoff_from_last_fresh_pressure_ms=pressure_age_ms)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware",required=True,type=Path,help="build.py --altitude-hold --native output")
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    out=args.output.resolve(); out.relative_to(ROOT/"build"); out.mkdir(parents=True,exist_ok=False)
    exe=args.firmware.resolve()/"rt-sil"
    cases={name:run(exe,out,name,mass=mass,inverted=reverse) for name,mass,reverse in
           (("nominal",2.5,False),("light",2.25,False),("heavy",2.75,False),("wrong_pressure_sign",2.5,True))}
    passed=all(all(cases[k]["checks"].values()) for k in ("nominal","light","heavy"))
    passed=passed and not cases["wrong_pressure_sign"]["checks"]["calm_true_height"]
    receipt=dict(status="passed" if passed else "failed",model="1-D vertical thrust lag and ideal ISA pressure",
                 cases=cases,**image_digests(args.firmware))
    (out/"result.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(json.dumps(receipt,indent=2))
    return int(not passed)

if __name__=="__main__":
    raise SystemExit(main())
