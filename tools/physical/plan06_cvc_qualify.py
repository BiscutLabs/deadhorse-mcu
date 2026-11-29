"""Qualify CVC on the GF180 timing models before using a routed package SDF."""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools import pdk
from tools.timing.usb_boundary import groups, table_range

FAMILY = "gf180mcu_fd_sc_mcu7t5v0"
CORNERS = {"SS": "ss_125C_3v00", "FF": "ff_n40C_3v60"}
TB = """`timescale 1ns/1ps
module fixture(input a,i0,i1,s,ck,d,rn, output z,m,q);
wire link;
CELLbuf_1 driver(.I(a),.Z(link));
CELLbuf_1 sink(.I(link),.Z(z));
`ifndef SEQ_ONLY
CELLmux2_1 mux(.I0(i0),.I1(i1),.S(s),.Z(m));
`endif
CELLdffrnq_1 ff(.CLK(ck),.D(d),.RN(rn),.Q(q));
endmodule
module tb;
reg a,i0,i1,s,ck,d,rn;
wire z,m,q;
fixture dut(a,i0,i1,s,ck,d,rn,z,m,q);
initial dut.ff.notifier=0;
initial begin
 #499.999 $display("BEFORE_CHECK %b",dut.ff.notifier);
 #0.002 $display("AFTER_CHECK %b",dut.ff.notifier);
end
initial begin
 a=0;i0=0;i1=0;s=0;ck=0;d=0;rn=1;
 #10 rn=0; #10 rn=1;
 #80 i0=1; #50 i0=0; #25 i1=1; #25 i0=1; #50 i0=0;
 #50 s=1; #50 s=0; #50 a=1;
 #95 d=1; #5 ck=1; #50 $display("END_CASE"); $finish;
end
always @(m) if ($realtime>50) $display("OBS m %b %.3f",m,$realtime);
always @(dut.driver.Z) if ($realtime>50) $display("OBS driver %b %.3f",dut.driver.Z,$realtime);
always @(dut.sink.CELLbuf_inst.I) if ($realtime>50) $display("OBS sink_in %b %.3f",dut.sink.CELLbuf_inst.I,$realtime);
always @(z) if ($realtime>50) $display("OBS z %b %.3f",z,$realtime);
always @(q) if ($realtime>50) $display("OBS q %b %.3f",q,$realtime);
always @(dut.ff.notifier) if ($realtime>50) $display("NOTIFIER %.3f",$realtime);
endmodule
""".replace("CELL", FAMILY + "__")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def characterize(lib_path):
    lib = lib_path.read_text()
    result = {}
    for key, cell, dest, source, condition in [
            ("buf","buf_1","Z","I",None), ("ff","dffrnq_1","Q","CLK",None),
            ("low","mux2_1","Z","I0","I1===1'b0"), ("high","mux2_1","Z","I0","I1===1'b1")]:
        cell_body = lib.split(f"  cell({FAMILY}__{cell}) {{", 1)[1].split("\n  cell(", 1)[0]
        pin, = [body for name, body in groups(cell_body,"pin") if name == dest]
        arc, = [body for _, body in groups(pin,"timing")
                if f'related_pin : "{source}"' in body and "cell_rise" in body
                and (f'sdf_cond : "{condition}"' in body if condition else "sdf_cond :" not in body)]
        result[key] = [round(table_range(next(groups(arc,t))[1], (0.10,0.10), (0.010,0.010))[0]*1000)
                       for t in ("cell_rise","cell_fall")]
    return result


def sdf(arcs, wire, select, setup, conditional_extra, case):
    def delay(value):
        return f"({value}:{value}:{value})"
    def pair(values):
        return " ".join(map(delay,values))
    def cell(instance, name, paths, check=""):
        return f'(CELL (CELLTYPE "{FAMILY}__{name}") (INSTANCE {instance}) (DELAY (ABSOLUTE {paths})) {check})'
    data_high = [v+conditional_extra for v in arcs["high"]]
    # Exercise both the archived OpenSTA spelling and the edge-qualified form.
    edges = ["(posedge S)", "(negedge S)"] if case.startswith("edge_") else ["S", "S"]
    fall_select = 11000 if case=="edge_asymmetric" else select
    selects = " ".join(f"(IOPATH {edge} Z {delay(value)} {delay(value)})"
                       for edge,value in zip(edges,(select,fall_select)))
    mux = f"""(COND I1===1'b0 (IOPATH I0 Z {pair(arcs['low'])}))
              (COND I1===1'b1 (IOPATH I0 Z {pair(data_high)}))
              {selects}"""
    checks = f"(TIMINGCHECK (SETUP (posedge D) (posedge CLK) {delay(setup)}))"
    cells = [f'(CELL (CELLTYPE "fixture") (INSTANCE) (DELAY (ABSOLUTE (INTERCONNECT driver.Z sink.I {delay(wire)} {delay(wire)}))))',
             cell("driver","buf_1",f"(IOPATH I Z {pair(arcs['buf'])})"),
             cell("sink","buf_1",f"(IOPATH I Z {pair(arcs['buf'])})"),
             cell("missing_ff" if case=="seq_bad_instance" else "ff","dffrnq_1",
                  f"(IOPATH CLK Q {pair(arcs['ff'])})",checks)]
    if not case.startswith("seq_"):
        cells.append(cell("mux","mux2_1",mux))
    return '(DELAYFILE (SDFVERSION "3.0") (DESIGN "fixture") (DIVIDER .) (TIMESCALE 1ps)\n'+"\n".join(cells)+')\n'


def observations(log):
    events = {}
    for name, value, ns in re.findall(r"^OBS (\w+) ([01xz]) ([\d.]+)$", log, re.M):
        events.setdefault(name,[]).append([value,int(Decimal(ns)*1000)])
    return events


def trial(directory, simulator, models, arcs, wire, case):
    directory.mkdir()
    # Deliberate fault values in ps. Both runs drive D exactly 5 ns before CLK.
    select = 11000 if case in ("long_select","edge_long") else 4000
    extra = 7000 if case == "conditional_data" else 0
    setup = 10000 if case == "seq_violation" else 2000
    annotations = directory/"probe.sdf"
    annotations.write_text(sdf(arcs, wire, select, setup, extra, case))
    args = [str(simulator),"+interp","+sdfverbose",str(directory.parent/"probe.v"),
            "-v",str(models[0]),"-v",str(models[1])]
    if case.startswith("seq_"):
        args.append("+define+SEQ_ONLY")
    if case != "seq_unannotated":
        args.extend(["+sdf_annotate","probe.sdf+tb.dut"])
    start = time.monotonic()
    proc = subprocess.run(args,cwd=directory,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=60)
    seconds = time.monotonic()-start
    log = proc.stdout
    (directory/"sim.log").write_text(log)
    rise, fall = arcs["low"]
    rise_high, fall_high = arcs["high"]
    buf = arcs["buf"][0]
    expected = dict(m=[["1",100000+rise],["0",150000+fall],["1",200000+rise_high+extra],
                       ["0",250000+fall_high+extra],["1",300000+select],
                       ["0",350000+(11000 if case=="edge_asymmetric" else select)]],
                    driver=[["1",400000+buf]],sink_in=[["1",400000+buf+wire]],
                    z=[["1",400000+2*buf+wire]],q=[["1",500000+arcs["ff"][0]]])
    if case.startswith("seq_"):
        del expected["m"]
    observed = observations(log)
    diagnostics = [line for line in log.splitlines() if re.search(r"\b(?:WARN|ERROR|FATAL)\*\*",line,re.I)]
    violations = [line for line in diagnostics if "timing violation" in line.lower()]
    other = [line for line in diagnostics if line not in violations]
    notifier = re.findall(r"^NOTIFIER ([\d.]+)$",log,re.M)
    notifier_samples = re.findall(r"^(?:BEFORE|AFTER)_CHECK ([01xz])$",log,re.M)
    normal = (proc.returncode==0 and "END_CASE" in log and observed==expected and
              not diagnostics and not notifier and notifier_samples==["0","0"])
    passed = normal
    if case == "seq_violation":
        passed = (proc.returncode==0 and "END_CASE" in log and len(violations)==1 and not other and
                  notifier_samples==["0","1"] and all(t=="500.000" for t in notifier)
                  and re.search(r"timing violation in tb\.dut\.ff \(diff\. 5000 ps\)\n\s*\$setup\(",log)
                  and observed.get("q")==[["x",500000+arcs["ff"][0]]]
                  and all(observed.get(key)==events for key,events in expected.items() if key!="q"))
    if case == "seq_bad_instance":
        passed = (proc.returncode==0 and "END_CASE" in log and len(diagnostics)==1 and
                  "[1378] (CELL instance missing_ff undefined" in diagnostics[0] and "1 SDF Errors" in log)
    if case == "seq_unannotated":
        passed = (proc.returncode==0 and "END_CASE" in log and not diagnostics and not notifier and
                  all(observed.get(key) and observed[key]!=expected[key] for key in expected))
    return dict(case=case,passed=bool(passed),seconds=seconds,command=args,exit=proc.returncode,
                expected_clean_ps=expected,observed_ps=observed,notifier_ns=notifier,notifier_samples=notifier_samples,diagnostics=diagnostics,
                sdf_sha256=digest(annotations))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output",required=True,type=Path)
    ap.add_argument("--simulator",required=True,type=Path)
    args = ap.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT/"build")
    sim = args.simulator.resolve()
    sim.relative_to(ROOT/"build")
    lockfile = Path(__file__).with_name("cvc.lock.json")
    lock = json.loads(lockfile.read_text())
    build = json.loads((sim.parent.parent/"result.json").read_text())
    if not (build["status"]=="pass" and sim==sim.parent.parent/build["executable"]
            and build["executable_sha256"]==digest(sim)==lock["executable_sha256"]
            and build["archive_sha256"]==lock["archive_sha256"] and build["lock_sha256"]==digest(lockfile)):
        raise ValueError("CVC binary or build receipt differs from the approved lock")
    out.mkdir(parents=True,exist_ok=False)
    (out/"probe.v").write_text(TB)
    models = pdk.models()
    report = dict(simulator_sha256=digest(sim),lock_sha256=digest(lockfile),testbench_sha256=digest(out/"probe.v"),
                  models={p.name:digest(p) for p in models},corners={})
    for corner, name in CORNERS.items():
        lib = pdk.liberty(name)
        arcs = characterize(lib)
        wire = 3200 if corner=="SS" else 1100
        report["corners"][corner] = dict(liberty_sha256=digest(lib),wire_ps=wire,cell_arcs_ps=arcs,
            trials=[trial(out/f"{corner}-{case}",sim,models,arcs,wire,case)
                    for case in ("good","long_select","edge_short","edge_long","edge_asymmetric",
                                 "conditional_data","seq_good","seq_violation","seq_unannotated","seq_bad_instance")])
    cases = [r for c in report["corners"].values() for r in c["trials"]]
    report["passed"] = all(r["passed"] for r in cases)
    (out/"result.json").write_text(json.dumps(report,indent=2)+"\n")
    for c, result in report["corners"].items():
        print(c,[(r["case"],r["passed"]) for r in result["trials"]])
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
