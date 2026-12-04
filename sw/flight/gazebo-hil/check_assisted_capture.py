"""Replay the full-right Xbox incident at recorded and uninterrupted external IMU cadence."""
import argparse
import hashlib
import json
import struct
from pathlib import Path
import subprocess
import sys

from check_altitude import ROOT,image_digests
sys.path.insert(0,str(ROOT/"dv/flight/gazebo"))
from realtime_audit import packets,rc_channels
from stream_link import observation
import stream_wire


def check(firmware,capture):
    meta=json.loads((capture/"result.json").read_bytes())
    wire=capture/"uart.wire"
    actual_sha=hashlib.sha256(wire.read_bytes()).hexdigest()
    if actual_sha!=meta["uart.wire_sha256"]: raise ValueError("wire capture changed")
    epoch=meta["initial"]["time_us"]
    imu=[]; radio=[]; off=None; prev=0; was_armed=False
    for _,packet in packets(wire,b"R",meta["session"]):
        r=observation(packet); kind=r["kind"]
        if kind in ("rc","spi"):
            t=(r["start_us"]-epoch)&0xffffffff
            if kind=="rc": radio.append((t+620,bytes.fromhex(r["frame"])))  # 26 bytes at 420 kbaud
            else: imu.append((t,r["seq"],r["axes"]))
        if kind=="pwm":
            if was_armed and prev and not r["oe_mask"] and off is None: off=(r["rise_us"]-epoch)&0xffffffff
            prev=r["oe_mask"]; was_armed|=bool(prev)
        if off is not None and imu and imu[-1][0]>off+120000: break
    if off is None: raise ValueError("missing recorded actuator cutoff")
    before=max(i for i,sample in enumerate(imu) if sample[0]<off)
    left, right=imu[before:before+2]
    if right[0]-left[0]<6000 or right[1]!=left[1]+1:
        raise ValueError("target incident lacks the IMU silence between contiguous external samples")
    active=[rc_channels(raw) for t,raw in radio if off-60000<=t<=off]
    if not active or not all(ch[0]>1650 and ch[4]>1400 for ch in active):
        raise ValueError("expected a still-armed, large rightward demand during the incident")
    # Before the incident we use measured SPI/RC starts on the bench timer.
    # The modulo-2ms sample phase is derived from the last 20 uninterrupted SPI starts.
    phase=sorted(s[0]%2000 for s in imu[before-19:before+1])[10]
    first=imu[0][0]
    origin=first-first%2000+phase
    if origin>first+1000: origin-=2000
    def slot(t): return (t-origin+1000)//2000
    rx={}
    for t,data in radio:
        bucket=max(0,slot(t)); rx[bucket]=rx.get(bucket,b"")+data
    recorded={}
    for t,seq,axes in imu:
        k=max(0,slot(t))
        if k in recorded and left[0]-100000<t<off:
            raise ValueError("ambiguous physical sensor scheduling near cutoff")
        recorded[k]=axes
    last=slot(left[0]); end=last+45
    regular=dict(recorded)
    # Read the original *transmitted* payloads as the physical sink can miss later samples.
    # Deliver them in original sequence without the recorded transport pause.
    offered={}
    for _,packet in packets(wire,b"W",meta["session"]):
        if packet["kind"]==stream_wire.IMU and left[1]<=packet["seq"]<=left[1]+45:
            offered[packet["seq"]]=struct.unpack_from("<6h",packet["payload"],8)
        if len(offered)==46: break
    measured={seq:tuple(axes) for t,seq,axes in imu if left[1]<=seq<=left[1]+45}
    if len(offered)!=46 or any(offered.get(seq)!=axes for seq,axes in measured.items()):
        raise ValueError("original transmitter samples do not match the pin-level incident")
    for j in range(1,46): regular[last+j]=offered[left[1]+j]
    runs={}
    for name,stream in (("recorded_gap",recorded),("uninterrupted_external_samples",regular)):
        lines=[]
        for k in range(end+1):
            axes=stream.get(k)
            lines.append((" ".join(map(str,axes)) if axes is not None else "no-imu")+" "+(rx.get(k,b"").hex() or "-"))
        result=subprocess.run([firmware/"rt-sil"],input="\n".join(lines)+"\n",capture_output=True,text=True,check=True)
        pwm=[list(map(int,line.split()[2:])) for line in result.stdout.splitlines()[1:]]
        if len(pwm)!=len(lines) or any(len(p)!=9 for p in pwm):
            raise ValueError(f"{name}: expected all nine native actuator widths for every release")
        if not all(min(p[:3])>1100 for p in pwm[last-90:last+1]):
            raise ValueError(f"{name}: MCU was not sustaining flight before the recorded gap")
        first_off=next((k for k in range(last+1,len(pwm)) if not any(pwm[k])),None)
        if name=="recorded_gap":
            if first_off!=last+3 or any(any(p) for p in pwm[first_off:]):
                raise ValueError("replay did not cut exactly 6ms after last sample and remain disarmed")
        elif first_off is not None or any(min(p[:3])<=1100 for p in pwm[last+1:]):
            raise ValueError("continuous external samples nevertheless caused cutoff during right demand")
        runs[name]=dict(cut_after_last_us=(first_off-last)*2000 if first_off else None,
                        minimum_motor_width_before_gap=min(min(p[:3]) for p in pwm[last-90:last+1]))
    return dict(wire_sha256=actual_sha,physical_all_off_us=off,last_spi_us=left[0],next_spi_us=right[0],
                physical_spi_gap_us=right[0]-left[0],last_pre_gap_imu_seq=left[1],transport_phase_us=phase,
                paired_transmitter_samples=len(offered),paired_pin_matches=len(measured),runs=runs)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("capture","firmware","output"): p.add_argument("--"+key,required=True,type=Path)
    args=p.parse_args();out=args.output.resolve();out.relative_to(ROOT/"build");out.mkdir(parents=True,exist_ok=False)
    proof=image_digests(args.firmware)
    try:
        proof.update(check(args.firmware.resolve(),args.capture.resolve()),status="passed")
    except (ValueError,subprocess.SubprocessError) as error:
        proof.update(status="failed",error=str(error));raise
    finally: (out/"result.json").write_text(json.dumps(proof,indent=2)+"\n")
    print(json.dumps(proof))
