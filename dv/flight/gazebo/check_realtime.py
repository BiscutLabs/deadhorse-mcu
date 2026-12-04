"""Boot the RC firmware on production RTL and independently score all nine pad signals."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import io_measure


def assess(folder):
    with (folder / "events.csv").open() as stream:
        edges = [(int(r["time_us"]), int(r["value"])) for r in csv.DictReader(stream) if r["kind"] == "oe"]
    bounds = [(32600,35000,511), (92600,95000,0), (122600,125000,511), (149000,154500,0),
              (182600,185000,511), (302600,307000,0), (332600,335000,511), (342200,345000,0),
              (362600,365200,511),(402600,405000,0)]
    if len(edges) != len(bounds):
        raise ValueError(f"unexpected arm/disarm edge count: {edges}")
    for (t, value), (lo, hi, want) in zip(edges, bounds, strict=True):
        if not lo<=t<=hi or value!=want:
            raise ValueError(f"unexpected arm/disarm at {t} us: {value}; expected {lo}..{hi}, {want}")
    with (folder / "pulses.csv").open() as stream:
        widths = [tuple(map(int,(r["time_us"],r["ch"],r["width_us"]))) for r in csv.DictReader(stream)]
    def sample(start):
        lo, hi = start+5500, start+11400
        return [median([us for t,i,us in widths if lo<=t<hi and i==ch]) for ch in range(9)]
    snapshots = {name:sample(ms*1000) for name,ms in
                 (("armed_idle",32),("trim",42),("roll",52),("pitch",62),("yaw",72),("thrust",82))}
    trim=snapshots["trim"]
    if snapshots["armed_idle"][:3] != [1000]*3 or max(abs(p-q) for p,q in
            zip(trim,[1350,1350,1280,1000,2000,1500,1500,1500,1500],strict=True))>1:
        raise ValueError(f"armed idle or centered trim differs: {snapshots}")
    def roll_ok(pair):
        return pair[0]-pair[1]>5
    if not roll_ok(snapshots["roll"]) or roll_ok(snapshots["roll"][1::-1]):
        raise ValueError("positive roll command or crossed-motor negative control")
    pitch=snapshots["pitch"]
    if not (pitch[2]>trim[2]+5 and pitch[0]+pitch[1]<trim[0]+trim[1]-5):
        raise ValueError(f"pitch allocation: {pitch}")
    if snapshots["yaw"][4]>=trim[4]-2 or snapshots["yaw"][3]!=trim[3]:
        raise ValueError(f"positive yaw should tilt the right rotor forward: {snapshots['yaw']}")
    disturbance = sample(205000)
    if disturbance[0]>=disturbance[1]-5:
        raise ValueError(f"positive measured roll failed to reduce relative left thrust: {disturbance}")
    if any(p<=q+10 for p,q in zip(snapshots["thrust"][:3], trim[:3], strict=True)):
        raise ValueError(f"throttle did not increase all three motors: {snapshots['thrust']}")
    if any(p[5:]!=[1500]*4 for p in snapshots.values()):
        raise ValueError("hover control surface deflected")
    return dict(oe_edges_us=edges, pwm_us=snapshots, captured_pulses=len(widths),
                positive_gyro_response_us=disturbance, swapped_front_negative="rejected", rtl_scenario_us=410000)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args=parser.parse_args()
    app=args.firmware.resolve()/"board-app"
    out=args.output.resolve(); out.relative_to(ROOT/"build")
    out.mkdir(exist_ok=False,parents=True)
    fw=json.loads((app/"expected.json").read_bytes())
    if fw["profile"]!="gazebo-realtime-crsf500": raise ValueError("wrong image")
    peer=out/"rt-peer"
    io_measure.run(io_measure.peer_link_command(args.model.resolve(),HERE/"realtime_peer.cpp",peer),out/"link.log")
    io_measure.run([peer,app/"slot-a.flash",app/"symbols",out/"pulses.csv",out/"events.csv"],out/"peer.log")
    summary=(out/"peer.log").read_text().split()
    if not summary or summary[0]!="PASS": raise ValueError("RTL timing or I/O check failed")
    counts={key:int(val) for item in summary[1:] for key,val in [item.split("=")]}
    result=dict(status="passed", profile=fw["profile"], flash_sha256=fw["sha256"],
                model_sha256=hashlib.sha256((args.model/"obj/VFlightIoProbe__ALL.a").read_bytes()).hexdigest(),
                source_commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                allocated_bytes=fw["allocation"], payload_bytes=fw["payload_bytes"],
                timer_period_cycles=16000, minimum_measured_slack_cycles=16000-counts["irq_to_publish_cycles"],
                **counts, **assess(out))
    (out/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
