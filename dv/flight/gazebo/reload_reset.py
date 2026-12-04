"""Qualify the registered, external reload request on the exact routed checkpoint."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[2] / "build"
LAUNCH = "gazebo_hil/extraEvent_imageLoader/held_reg/C"
CAPTURE = "button[1].captured_reg"


def validate(rows):
    expected = {("release","max","PRE"):20.833, ("release","min","PRE"):0.0,
                ("assert_pulse","max","Q"):20.833}
    if len(rows) != len(expected):
        raise ValueError("Missing an external cold-reset timing check")
    for row in rows:
        leg = row["endpoint"].removeprefix(CAPTURE+"/")
        key = (row["role"], row["delay"], leg)
        if (key not in expected or row["launch"]!=LAUNCH or row["endpoint"]!=CAPTURE+"/"+leg or
                (row["from"],row["to"])!=("mmcm48","por") or
                not abs(float(row["requirement_ns"])-expected.pop(key))<=.001 or
                not float(row["slack_ns"])>=0):
            raise ValueError("Unqualified external cold-reset launch, constraint or margin")


def run(checkpoint, out):
    out.relative_to(BUILD)
    out.mkdir(parents=True,exist_ok=False)
    script = HERE/"verify_reload_reset.tcl"
    def identities():
        result={}
        for path in (checkpoint,script,HERE/"reload_reset.py"):
            with path.open("rb") as stream:
                result[path.name]=hashlib.file_digest(stream,"sha256").hexdigest()
        return result
    inputs=identities()
    (out/"inputs.json").write_text(json.dumps(inputs,indent=2)+"\n")
    with (out/"audit.log").open("w") as log:
        subprocess.run([shutil.which("vivado"),"-mode","batch","-nojournal","-nolog","-source",str(script),
                        "-tclargs",str(checkpoint)],cwd=out,stdout=log,stderr=subprocess.STDOUT,check=True)
    if "PASS qualified reloadable cold-reset assertion and release" not in (out/"audit.log").read_text().splitlines():
        raise ValueError("Incomplete routed cold-reset timing check")
    with (out/"reset-timing.tsv").open() as stream:
        rows=list(csv.DictReader(stream,delimiter="\t"))
    validate(rows)
    for key,value in (("endpoint","button[0].captured_reg/PRE"),("launch",CAPTURE+"/C"),
                      ("slack_ns","-0.001"),("requirement_ns","1000")):
        corrupt=[dict(r) for r in rows]
        corrupt[0][key]=value
        try:
            validate(corrupt)
        except ValueError:
            continue
        raise ValueError("Cold-reset timing negative control did not fail: "+key)
    if inputs!=identities():
        raise ValueError("Cold-reset checkpoint or checker changed while running")
    return inputs


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    run(args.checkpoint.resolve(strict=True),args.output.resolve())
    print("PASS routed loader cold reset and four negative controls")
