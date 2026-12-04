"""Directed assisted-flight firmware tests using external receiver bytes, IMU counts and motor outputs."""
import argparse
from collections import deque
import json
import math
import os
from pathlib import Path
import statistics
import subprocess

from check_altitude import ROOT,image_digests,rc_frame


def braking_distance(exe,origin,direction,trace,*,neutral_release=False,wide=False):
    """Coupled horizontal/vertical point mass, pitch inertia and first-order rotor response."""
    dt=.002
    x,v,angle,omega=origin,0.,0.,0.
    height=vertical_speed=0.
    pressure=round(16*101325)
    f=[0.]*3
    peak=0.
    at_reverse=None
    release_tick=4200 if neutral_release else 7200
    end_tick=7000 if neutral_release else 9200
    sensor_history=deque([(origin,0.,0.,0.,0.)]*(30 if neutral_release else 0))
    release_samples=[]
    with subprocess.Popen([exe],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,bufsize=1) as mcu:
        if mcu.stdout.readline().strip()!="READY": raise ValueError("missing native greeting")
        for i in range(end_tick):
            sensor_history.append((x,v,height,omega,sum(f)))
            sx,sv,sh,so,sf=sensor_history.popleft()
            if i%50==0:
                metre, speed = (1., .025) if wide else (.04, .01)
                fix=[round(1024+sx/metre),1024,round(1024+sv/speed),1024,1+(i//50)%2047]
                if min(fix[:4])<=0 or max(fix[:4])>=2047:
                    raise ValueError("outward motion exhausted the encoded GNSS range")
            forward=0 if i<1500 else direction
            if i>=release_tick: forward=0 if neutral_release else -direction
            if i%10==0: pressure=round(16*101325*(1-2.25577e-5*sh)**5.25588)
            frame=rc_frame(i>=160,0,True,.6 if 270<=i<900 else 0,
                           pressure,i//10,
                           [(1,round(992+819*forward)),(7,0x5a6 if wide else 0x5a5),*enumerate(fix,11)])
            specific_force=sf/2.5
            imu=round(2048*(max(9.80665,specific_force) if sh<=0 else specific_force)/9.80665)
            mcu.stdin.write(f"0 0 {imu} 0 {round(so*16.4*180/math.pi)} 0 {frame if i%5==0 else '-'}\n")
            mcu.stdin.flush()
            words=mcu.stdout.readline().split()
            if words[:2]!=["PWM",str(i)]: raise ValueError("native motor readback")
            for j,pulse in enumerate(map(int,words[2:5])):
                f[j]+=(max(0,pulse-1000)*.025-f[j])*(1-math.exp(-dt/.04))
            omega+=(.30*f[2]-.12*(f[0]+f[1]))/.15*dt
            angle+=omega*dt
            vertical_speed+=(sum(f)*math.cos(angle)/2.5-9.80665)*dt
            height+=vertical_speed*dt
            if height<0:
                height=vertical_speed=angle=omega=0.
            v+=(sum(f)*math.sin(angle)-.1*v*abs(v)) / 2.5*dt
            x+=v*dt
            if i%50==0:
                trace.write(f"{i} {forward} {x:.5f} {v:.5f} {angle:.5f} {omega:.5f} {','.join(words[2:5])}\n")
            if i<=release_tick: peak=max(peak,direction*(x-origin))
            if i==release_tick: at_reverse=x
            if neutral_release and i>=release_tick: release_samples.append((x,v))
        mcu.stdin.close()
        if mcu.wait(timeout=3): raise ValueError("native firmware stopped")
    if neutral_release:
        return dict(sensor_delay_ms=60,speed_at_release_m_s=release_samples[0][1],
                    coast_m=max(direction*(position-at_reverse) for position,_ in release_samples),
                    max_rebound_m_s=max(0.,max(-direction*speed for _,speed in release_samples)),
                    max_speed_after_3s_m_s=max(abs(speed) for _,speed in release_samples[1500:]))
    return dict(outward_m=peak,inward_m=-direction*(x-at_reverse))


class Radio:
    def __init__(self,east=0.,*,wide=False):
        self.east=east
        self.wide=wide
        self.rows=[]
        self.pressure_seq=2040
        self.pa=round(16*101325)
        self.token=2045
        self.fix=[1024,1024,1024,1024,0]

    def send(self,n,*,armed=True,climb=0.,right=0.,forward=0.,yaw=0.,z=0.,z_end=None,
             e=None,north=0.,ve=0.,vn=0.,fix="valid",gyro=0,radio=True,pressure=True):
        first=len(self.rows)
        for j in range(n):
            i=first+j
            if i%10==0 and pressure:
                self.pressure_seq=(self.pressure_seq+1)%2048
                height=z if z_end is None else z+(z_end-z)*(j+1)/n
                self.pa=round(16*101325*(1-2.25577e-5*height)**5.25588)
            if i%50==0 and fix=="valid":
                self.token=self.token%2047+1
                metre, speed = (1., .025) if self.wide else (.04, .01)
                self.fix=[round(1024+(self.east if e is None else e)/metre),round(1024+north/metre),
                          round(1024+ve/speed),round(1024+vn/speed),self.token]
            words=[1024,1024,1024,1024,0] if fix=="absent" else self.fix
            axes=[(0,round(992+819*right)),(1,round(992+819*forward)),(3,round(992+819*yaw))]
            frame=rc_frame(armed,0,True,climb,self.pa,self.pressure_seq,
                           [*axes,(7,0x5a6 if self.wide else 0x5a5),*enumerate(words,11)])
            self.rows.append(f"0 0 2048 0 0 {gyro} "+(frame if radio and i%5==0 else "-"))
        return first

    def launch(self):
        self.send(160,armed=False)
        idle=self.send(100)
        self.send(350,climb=.65)
        self.send(600,climb=.65,z_end=1.)
        self.send(150,z=1.)
        return idle

    def play(self,exe):
        proc=subprocess.run([exe],text=True,input="\n".join(self.rows)+"\n",capture_output=True,check=True,
                            env={**os.environ,"DH_POSITION_TRACE":"1"})
        pins=[list(map(int,r.split()[2:])) for r in proc.stdout.splitlines()[1:]]
        states=[list(map(int,r.split()[1:])) for r in proc.stderr.splitlines() if r.startswith("POS ")]
        if not len(pins)==len(states)==len(self.rows): raise ValueError("incomplete native firmware trace")
        return pins,states


def check(exe):
    r=Radio()
    r.send(80,armed=True,climb=.65)  # stale-high reconnect
    r.send(150,armed=False)
    idle=r.send(100)
    r.send(350,climb=.6,fix="absent")
    rejected=r.send(200,climb=.6)
    r.send(80)
    launching=r.send(500,climb=.6,z_end=.7)
    r.send(150,z=.7)
    ahead=r.send(500,z=.7,forward=.5)
    stop=r.send(350,z=.7)
    east=r.send(450,z=.7,right=.5)
    missing=r.send(350,z=.7,right=.5,fix="frozen")
    restored=r.send(260,z=.7,e=5.,north=3.)
    off=r.send(150,armed=False,z=.7)
    r.send(300,armed=False,z=.7,z_end=0.)
    r.send(200,armed=False)
    # Known external +90 degree yaw during disarm. At yaw +90 body-forward is north.
    r.send(500,armed=False,gyro=1476)
    r.send(150,armed=False)
    second=r.send(200)
    r.send(500,climb=.6,z_end=.7)
    rotated=r.send(450,z=.7,forward=.5)
    lost=r.send(100,z=.7,radio=False)
    reconnect=r.send(150,z=.7,climb=.8)
    pins,s=r.play(exe)
    if any(any(p) for p in pins[:80]) or not all(p[:3]==[1000]*3 for p in pins[idle+8:launching]):
        raise ValueError("arming or previously rejected climb caused powered takeoff")
    if s[rejected+190][2] or not s[launching+300][2] or min(pins[launching+300][:3])<1100:
        raise ValueError("launch must require fresh ground data and a new positive climb edge")
    # POS fields: tick,us,flying,tracking,anchor_e,anchor_n,rate_e,rate_n,roll_half,pitch_half.
    if s[ahead+250][6]<.4*65536 or abs(s[ahead+250][7])>.05*65536 or s[ahead+250][9]<=0:
        raise ValueError("forward command must request positive east speed and positive body pitch")
    if s[east+250][7]>-.4*65536 or abs(s[east+250][6])>.05*65536 or s[east+250][8]<=0:
        raise ValueError("right command must request negative north speed and positive roll")
    # Compare total front-minus-rear torque independently of common collective.
    before=statistics.median((p[0]+p[1]-2000)*.4-(p[2]-1000) for p in pins[ahead-24:ahead])
    commanded=statistics.median((p[0]+p[1]-2000)*.4-(p[2]-1000) for p in pins[ahead+80:ahead+120])
    if commanded>=before-5 or max(p[0]-p[1] for p in pins[east+50:east+200])<8:
        raise ValueError("external timer compare values do not produce the requested pitch/roll torques")
    if max(abs(s[stop+340][k]) for k in (6,7))>.05*65536:
        raise ValueError("centered sticks failed to latch stationary position")
    if s[missing+330][3] or max(abs(s[missing+330][k]) for k in (8,9))>100 or min(pins[missing+330][:3])<=1100:
        raise ValueError("stale GNSS must level the aircraft while altitude remains active")
    if not s[restored+200][3] or abs(s[restored+200][4]/65536-5.)>.05 or abs(s[restored+200][5]/65536-3.)>.05:
        raise ValueError("GNSS recovery tried to fly back to an obsolete anchor")
    if any(any(p) for p in pins[off+10:second]) or not all(p[:3]==[1000]*3 for p in pins[second+10:second+190]):
        raise ValueError("deliberate rearm on the pad must idle the motors")
    if abs(s[rotated+350][6])>.08*65536 or s[rotated+350][7]<.39*65536:
        raise ValueError(f"rotated rearm failed to command body-forward to north: {s[rotated+350]}")
    if any(any(p) for p in pins[lost+53:reconnect+150]):
        raise ValueError("receiver loss or held-arm reconnect permitted motor output")

    boundaries={}
    for side in (-1,1):
        r=Radio(east=side*37.96)
        r.launch()
        outward=r.send(500,z=1,forward=side)
        inward=r.send(650,z=1,forward=-side)
        _,s=r.play(exe)
        outward_speed=side*s[outward+475][6]/65536
        inward_speed=-side*s[inward+625][6]/65536
        if not 0<=outward_speed<.08 or inward_speed<.92:
            raise ValueError(f"position guard lost inward authority {side}: {outward_speed}, {inward_speed}")
        boundaries[side]=[outward_speed,inward_speed]
    return dict(ground_interlock=True,forward_and_right_torques=True,gnss_loss_retains_height=True,
                recovered_anchor_m=[5,3],second_flight_forward_after_90deg="north",receiver_lockout=True,
                edge_outward_inward_m_s=boundaries)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--firmware",required=True,type=Path)
    p.add_argument("--output",required=True,type=Path)
    args=p.parse_args()
    out=args.output.resolve(); out.relative_to(ROOT/"build"); out.mkdir(parents=True,exist_ok=False)
    receipt=image_digests(args.firmware)
    try:
        receipt.update(check(args.firmware.resolve()/"rt-sil"),status="passed")
        travel={}
        for origin,direction in ((36,1),(-36,-1),(0,1)):
            with (out/f"boundary-{origin}.log").open("w") as trace:
                travel[origin]=braking_distance(args.firmware.resolve()/"rt-sil",origin,direction,trace)
            outward,inward=travel[origin]["outward_m"],travel[origin]["inward_m"]
            if inward<1. or (origin and not 1.2<outward<2.5) or (origin==0 and outward<5):
                raise ValueError(f"closed-loop boundary braking or inward authority at {origin} m: {travel[origin]}")
        receipt["closed_loop_boundary"]=travel
        receipt["neutral_release"]={}
        for direction in (-1,1):
            with (out/f"release-{direction}.log").open("w") as trace:
                braking=braking_distance(args.firmware.resolve()/"rt-sil",0,direction,trace,neutral_release=True)
            receipt["neutral_release"][direction]=braking
            if not (.90<direction*braking["speed_at_release_m_s"]<1.15 and braking["coast_m"]<1.30
                    and braking["max_rebound_m_s"]<.20 and braking["max_speed_after_3s_m_s"]<.25):
                raise ValueError(f"delayed full-stick release failed to brake and settle: {braking}")
    except (ValueError,subprocess.SubprocessError) as error:
        receipt.update(status="failed",error=str(error))
        raise
    finally:
        (out/"result.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(json.dumps(receipt))
