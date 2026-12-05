"""Measure the conversion image on the unified production RTL with external SPI/UART traffic."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(HERE.parent))
from io_measure import peer_link_command


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(model, firmware, out, report):
    src=HERE/"realtime_peer.cpp"
    elf=firmware/"board-app"
    image=elf/"slot-a.flash"
    expected=json.loads((elf/"expected.json").read_bytes())
    if expected["profile"]!="gazebo-realtime-vtol500" or digest(image)!=expected["sha256"]:
        raise ValueError("expected a matching VTOL release")
    report.update(firmware_sha256=digest(image),peer_sha256=digest(src),
                  stimulus_sha256=digest(HERE/"vtol_timing.hh"),scorer_sha256=digest(Path(__file__)),
                  production_model_sha256=digest(model/"obj/VFlightIoProbe__ALL.a"),
                  command=["-DVTOL_TIMING",expected["profile"]])
    exe=out/"vtol-peer"
    link=peer_link_command(model,src,exe)
    link.insert(1,"-DVTOL_TIMING")
    with (out/"link.log").open("w") as log:
        subprocess.run(link,stdout=log,stderr=subprocess.STDOUT,check=True)
    with (out/"peer.log").open("w") as log:
        subprocess.run([exe,image,elf/"symbols",out/"pulses.csv",out/"events.csv"],
                       stdout=log,stderr=subprocess.STDOUT,check=True)
    with (out/"pulses.csv").open() as f:
        pulses=[(int(r["time_us"]),int(r["ch"]),int(r["width_us"])) for r in csv.DictReader(f)]
    def widths(channel, start, end):
        seq=[width for t,c,width in pulses if c==channel and start<=t<end]
        if len(seq)<(end-start)//4000-2:
            raise ValueError("incomplete physical PWM coverage")
        return seq
    for ch,us in ((0,1000),(1,1000),(3,2000),(4,1500)):
        if set(widths(ch,2140000,2335000))!={us}:
            raise ValueError("wing-borne overspeed must lock tail pusher and idle front lift rotors")
    if min(widths(0,2390000,2550000))<=1000:
        raise ValueError("front lift motor did not restart on reverse request")
    with (out/"events.csv").open() as f:
        events=list(csv.DictReader(f))
    oe=[(int(e["time_us"]),int(e["value"])) for e in events if e["kind"]=="oe"]
    if len(oe)!=2 or oe[0][1]!=511 or oe[1][1]!=0 or not 2640000<=oe[1][0]<=2670000:
        raise ValueError("incomplete all-pad enable / stale-pressure shutdown trace")
    maxima={}
    for name,start,end in (("hover",500000,1050000),("forward_conversion",1720000,2080000),
                           ("wing_borne",2140000,2335000),("back_conversion",2370000,2550000)):
        cycles=[int(e["value"]) for e in events if e["kind"]=="publish_cycles" and start<=int(e["time_us"])<end]
        if len(cycles)<(end-start)//2000-2 or max(cycles)>=16000:
            raise ValueError(f"{name} release coverage or timing")
        maxima[name]={"samples":len(cycles),"worst_cycles":max(cycles),"nominal_margin":16000-max(cycles)}
    report.update(mode_cycles=maxima,output_enables=oe,metrics=(out/"peer.log").read_text().strip())


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model",type=Path,required=True)
    parser.add_argument("--firmware",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    a=parser.parse_args()
    out=a.output.resolve(); out.relative_to(ROOT/"build"); out.mkdir(parents=True,exist_ok=False)
    report={"status":"failed"}
    try:
        run(a.model.resolve(),a.firmware.resolve(),out,report)
        report["status"]="passed"
        print(json.dumps(report))
    except (ValueError,subprocess.SubprocessError) as error:
        report["error"]=str(error)
        raise
    finally:
        (out/"result.json").write_text(json.dumps(report,indent=2)+"\n")
