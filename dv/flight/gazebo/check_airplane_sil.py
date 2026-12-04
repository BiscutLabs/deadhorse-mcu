"""Run the pitch and bank pilot against the native Gazebo/MCU pair and replay every output."""
import argparse
import json
from pathlib import Path
import subprocess

from airplane_audit import AIRPLANE, score_native
from assisted_pilot import AssistedRadio
from check_assisted_sil import collect, digest, verify
from live_plant import LivePlant
from realtime_audit import require
from runtime import BUILD, HERE, ROOT, inside


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware",type=Path,required=True,help="native-capable VTOL build directory")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--history-samples",type=int,choices=(30,40),default=30)
    parser.add_argument("--guest-token",type=int,help=argparse.SUPPRESS)
    args=parser.parse_args()
    folder=args.output.resolve()
    folder.relative_to(BUILD)
    build=args.firmware.resolve()
    exe=build/"rt-sil"
    manifest=json.loads((build/"board-app/expected.json").read_bytes())
    require(manifest["profile"]=="gazebo-realtime-vtol500" and manifest["native_sha256"]==digest(exe)
            and manifest["sha256"]==digest(build/"board-app/slot-a.flash"),"unmatched VTOL build")
    if args.guest_token is not None:
        collect(folder,exe,args.guest_token,history_samples=args.history_samples,radio_history=16,
                vtol=True,receiver=AssistedRadio(scenario=AIRPLANE,vtol=True))
        return verify(folder,exe,history_samples=args.history_samples,radio_history=16,vtol=True,
                      scorer=score_native)
    folder.mkdir(parents=True,exist_ok=False)
    names=("airplane_audit.py","check_airplane_sil.py","vtol_audit.py","check_assisted_sil.py",
           "realtime_audit.py","assisted_pilot.py","altitude_pilot.py","receiver.py","live_plant.py",
           "live_link.hh","stallion.sdf","stallion_system.cc","stallion_forces.hh","environment.json")
    inputs=dict(native_sha256=digest(exe),flash_sha256=manifest["sha256"],
                commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
                history_samples=args.history_samples,radio_history_samples=16,
                sources={name:digest(HERE/name) for name in names})
    (folder/"inputs.json").write_text(json.dumps(inputs,indent=2)+"\n")
    plant=LivePlant(folder,gui=False,navigation=True)
    try:
        plant.start_server(publish_port=False)
        plant.runtime.execute("python3","-B",inside(Path(__file__)),"--output",inside(folder),
                              "--firmware",inside(build),"--history-samples",str(args.history_samples),
                              "--guest-token",str(plant.token))
        return True
    finally:
        plant.close()


if __name__=="__main__":
    raise SystemExit(not main())
