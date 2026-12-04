"""Score overshoot and counter-rotation when a pilot releases the hover yaw stick."""
import argparse
import json
import math
from pathlib import Path
import statistics

from assisted_audit import angle_delta, yaw_of
from assisted_pilot import ARMED, DISARMED, AssistedRadio
from hover_ringdown import STEP_NS, board_frames, digest, native_frames
from realtime_audit import require
from receiver import AssistedDemand


# The Xbox recording contained an 8.3 s full turn, a neutral interval, and
# an opposite 0.38 s tap. Mirror the sequence to exercise both tilt servos.
YAW_RELEASE = (
    ("pad", 1., DISARMED), ("arm", 1., ARMED), ("climb", 3., AssistedDemand(armed=True,climb=.65)),
    ("hover", 2., ARMED), ("turn-right", 8.3, AssistedDemand(armed=True,yaw_left=-1.)),
    ("center-first", 2.3, ARMED), ("tap-left", .38, AssistedDemand(armed=True,yaw_left=1.)),
    ("center-tap", 3., ARMED), ("turn-left", 8.3, AssistedDemand(armed=True,yaw_left=1.)),
    ("center-second", 2.3, ARMED), ("tap-right", .38, AssistedDemand(armed=True,yaw_left=-1.)),
    ("center-last", 3., ARMED),
    # After every yaw window has closed, excite both GNSS axes for the native
    # sensor-versus-odometry check on this same capture.
    ("diagonal", 2., AssistedDemand(armed=True,right=.75,forward=.75)), ("brake", 1.5, ARMED),
)


def score(frames, *, mirrored):
    data = []
    previous = None
    unwrapped = 0.
    for stamp, sec, z, quat, ch, healthy in frames:
        heading = yaw_of(quat)
        if previous is not None:
            require(stamp-data[-1][0] == STEP_NS, "missing physical pose in yaw test")
            unwrapped += math.degrees(angle_delta(heading, previous))
        previous = heading
        yaw = ch[3]-992 if ch is not None else 0
        # CH3 is the bench VTOL forward-flight request. Only score upright hover pilot input.
        hover = ch is not None and ch[2] < 600 and ch[4] > 1400 and z > .30
        cmd = 1 if yaw > 300 else -1 if yaw < -300 else 0 if abs(yaw)<=80 else None
        data.append((stamp, sec, unwrapped, cmd, hover, healthy, z))

    events = []
    i = 0
    while i < len(data):
        direction = data[i][3]
        if not direction or not data[i][4]:
            i += 1
            continue
        start = i
        while i<len(data) and data[i][4] and data[i][3] == direction:
            i += 1
        if i-start < 140:  # at least 0.28 s of deliberately deflected stick
            continue
        # An analog stick may traverse the deadband shoulder over a few radio frames.
        shoulder=i
        while i<len(data) and data[i][3] is None and i-shoulder<40:
            i+=1
        release = i
        while i<len(data) and data[i][4] and data[i][3]==0 and i-release<1000:
            i+=1
        if i-release < 750:  # at least 1.5 s of continuous release
            continue
        trajectory=data[release:i]
        require(all(v[5] for v in data[start:i]), "sensor or output loss during a scored yaw maneuver")
        displacements=[direction*(v[2]-trajectory[0][2]) for v in trajectory]
        # 20ms backward differences depend only on measured attitude, and tolerate quaternion wrap.
        rates=[(displacements[k]-displacements[k-10])/.020 for k in range(10,len(trajectory))]
        high=drawdown=0.
        for a in displacements:
            high=max(high,a)
            drawdown=max(drawdown,high-a)
        held_s=(release-start)*.002
        motion=direction*(data[release][2]-data[start][2])
        entry_rate=max(direction*(data[k][2]-data[k-10][2])/.020 for k in range(start+10,release))
        long=held_s>=2.
        events.append(dict(release_s=data[release][1], direction=direction, sustained=long, hold_s=held_s,
                           command_travel_deg=motion, mean_command_deg_s=motion/held_s,
                           peak_command_deg_s=entry_rate,
                           stop_travel_deg=max(displacements), rebound_deg=drawdown,
                           peak_rebound_deg_s=max(0.,-min(rates)), final_rate_deg_s=statistics.median(rates[-25:]),
                           height_span_m=max(p[6] for p in data[start:i])-min(p[6] for p in data[start:i])))
    kinds={(m["direction"],m["sustained"]) for m in events}
    coverage=(len(kinds)==4 if mirrored else len(kinds)>=2 and {s for _,s in kinds}=={False,True})
    checks=dict(representative_commands=coverage,
                commanded_rotation=coverage and all((m["mean_command_deg_s"]>=35 if m["sustained"] else
                                   m["command_travel_deg"]>=2) for m in events),
                controlled_entry_rate=coverage and all(m["peak_command_deg_s"]<=55 for m in events),
                stops_without_counter_rotation=coverage and all(m["rebound_deg"]<=2 and
                                   m["peak_rebound_deg_s"]<=5 and m["stop_travel_deg"]<=18 for m in events),
                settled_rate=coverage and all(abs(m["final_rate_deg_s"])<=3 for m in events))
    return dict(status="passed" if all(checks.values()) else "failed", checks=checks, events=events)


def audit(folder, meta=None):
    folder=Path(folder)
    files={"events.jsonl": digest(folder/"events.jsonl")}
    if (folder/"uart.wire").is_file():
        if meta is None:
            meta=json.loads((folder/"result.json").read_bytes())
        files["uart.wire"]=digest(folder/"uart.wire")
        require(all(meta[name+"_sha256"]==sha for name,sha in files.items()), "yaw capture digest mismatch")
        frames=board_frames(folder,meta)
        mirrored=meta["source"]!="xbox-vtol"
        firmware=meta["loader"]["flash_sha256"]
    else:
        frames=native_frames(folder)
        mirrored=True
        inputs=json.loads((folder/"inputs.json").read_bytes())
        firmware=inputs["flash_sha256"]
        if (folder/"native-result.json").is_file():
            native=json.loads((folder/"native-result.json").read_bytes())
            require(native["events_sha256"]==files["events.jsonl"] and
                    native["native_sha256"]==inputs["native_sha256"] and native["replayed_all_pwm"],
                    "native yaw replay identity mismatch")
    return dict(**score(frames,mirrored=mirrored),files=files,flash_sha256=firmware)


def audit_board(folder, meta):
    from realtime_audit import audit as audit_transport
    result=audit_transport(folder,meta)
    yaw=audit(folder,meta)
    result["checks"].update(yaw["checks"])
    result["hover_yaw"]=yaw
    return result


def verify_native(folder,exe,history):
    from check_assisted_sil import verify

    def handling(_data):
        result=score(native_frames(folder),mirrored=True)
        return result["checks"], result["events"]

    return verify(folder,exe,history_samples=history,radio_history=16,vtol=True,scorer=handling)


def run_native(args):
    from check_assisted_sil import collect
    from live_plant import LivePlant
    from runtime import BUILD, inside
    folder,exe=args.output.resolve(),args.firmware.resolve()
    folder.relative_to(BUILD)
    meta=json.loads((exe.parent/"board-app/expected.json").read_bytes())
    require(meta["profile"]=="gazebo-realtime-vtol500" and meta["native_sha256"]==digest(exe)
            and meta["sha256"]==digest(exe.parent/"board-app/slot-a.flash"),"expected matching VTOL images")
    if args.guest_token:
        collect(folder,exe,args.guest_token,history_samples=args.history_samples,radio_history=16,
                vtol=True,receiver=AssistedRadio(scenario=YAW_RELEASE,vtol=True))
        verify_native(folder,exe,args.history_samples)
        return
    plant=LivePlant(folder,gui=False,navigation=True)
    try:
        plant.start_server(publish_port=False)
        (folder/"inputs.json").write_text(json.dumps(dict(flash_sha256=meta["sha256"],native_sha256=digest(exe),
                             history_samples=args.history_samples,radio_history_samples=16))+"\n")
        plant.runtime.execute("python3","-B",inside(Path(__file__)),"--firmware",inside(exe),
                              "--output",inside(folder),"--history-samples",str(args.history_samples),
                              "--guest-token",str(plant.token))
    finally:
        plant.close()
    result=audit(folder)
    (folder/"yaw-result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
    raise SystemExit(result["status"]!="passed")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture",type=Path)
    mode.add_argument("--firmware",type=Path,help="run the native VTOL executable in Gazebo")
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--history-samples",type=int,choices=(30,40),default=40)
    p.add_argument("--guest-token",type=int,help=argparse.SUPPRESS)
    opts=p.parse_args()
    if opts.firmware:
        run_native(opts)
    else:
        result=audit(opts.capture)
        with opts.output.open("x") as out:
            json.dump(result,out,indent=2)
        print(json.dumps(result,indent=2))
        raise SystemExit(result["status"]!="passed")
