"""Verify both non-flight ROM images by their physical timer-port waveforms in production RTL."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(HERE.parent))
from io_measure import peer_link_command


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--images",required=True,type=Path)
    p.add_argument("--model",required=True,type=Path)
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--full-window",action="store_true",help="score full application window and wrong tail signature")
    args = p.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT/"build")
    out.mkdir(parents=True,exist_ok=False)
    peer = out/"marker-peer"
    subprocess.run(peer_link_command(args.model.resolve(),HERE/"marker_peer.cpp",peer),check=True)
    result = {}
    cases = (("full","full",1160),("full-alt","full-alt",1240),("wrong-image","full-alt",1160)) if args.full_window else (
        ("A","A",1000),("B","B",1080),("wrong-image","B",1000))
    if args.full_window:
        a,b = [(args.images/name/"marker.bin").read_bytes() for name in ("full","full-alt")]
        if len(a)!=30720 or len(b)!=30720 or a[:-4]!=b[:-4] or a[-4:]==b[-4:]:
            raise ValueError("full-window controls must differ only in the last initialized SRAM word")
    for name,dirname,base in cases:
        image = args.images/dirname/"marker.flash"
        run = subprocess.run([peer,image,str(base),*(["--full-window"] if args.full_window else [])],text=True,capture_output=True)
        log = (run.stdout+run.stderr).strip()
        print(name,log,flush=True)
        if name=="wrong-image":
            if run.returncode==0 or "PWM marker width" not in log:
                raise ValueError("wrong-image negative control did not detect different output")
        else:
            run.check_returncode()
        result[name] = dict(flash_sha256=hashlib.sha256(image.read_bytes()).hexdigest(),evidence=log)
    (out/"result.json").write_text(json.dumps(dict(status="passed",cases=result),indent=2)+"\n")


if __name__=="__main__":
    main()
