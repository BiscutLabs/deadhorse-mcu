"""Unbounded one-transition induction on the T40 finite-transfer range job.

The initial case and the transition case prove the *conjunction* of all
strengthening predicates and the original assertion. No helper becomes an
environment assumption. The separately mutated START fence is checked from
reset with the unchanged original assertion.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[4]
TOP = "DmaSafetyFormal"
RANGE = "d.assert__chisel3_builtin_2"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def invariants():
    def n(name):
        return f"(|{TOP}_n d.{name}| s)"
    state, selected = n("state"), n("selected")
    clauses = [f"(|{TOP}_a| s)"]
    for i in range(4):
        active, addr, count, endpoint = (n(f"{k}_{i}") for k in ("active", "address", "left", "selector"))
        stride_words = f"(bvuge {endpoint} (_ bv8 5))"
        items = f"((_ zero_extend 17) {count})"
        span = f"(ite {stride_words} (bvshl {items} (_ bv2 33)) {items})"
        end = f"(bvadd ((_ zero_extend 1) {addr}) {span})"
        clauses.append(f"(=> {active} (and (distinct {count} #x0000) (bvuge {addr} #x20000000) (bvule {end} (_ bv536887296 33))))")
        clauses.append(f"(=> (and (distinct {state} #b000) (= {selected} (_ bv{i} 2))) {active})")
        # Finite-3 drives descriptor.circular low. Prove the stored copy
        # from reset and across every edge; arbitrary induction states can
        # otherwise invent a circular reload from unconstrained settings.
        clauses.append(f"(not {n(f'ring_{i}')})")
    payload = n("payload_addr")
    clauses.append(f"(=> {n('mReq')} (and (= {state} #b001) (bvuge {payload} #x20000000) (bvult {payload} #x20004000)))")
    return f"(define-fun invariant ((s |{TOP}_s|)) Bool (and\n  " + "\n  ".join(clauses) + "))\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "emit", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--reuse-fault", type=Path,
                        help="Reuse the already-executed identical BTOR fault")
    args = parser.parse_args()
    baseline, emit, out = (p.resolve() for p in (args.baseline, args.emit, args.output))
    for p in (baseline, emit, out):
        p.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    elapsed = time.monotonic()
    utc = lambda: datetime.now(timezone.utc).isoformat()
    receipt = {"status":"incomplete","start_utc":utc(),"commands":[],"commit":subprocess.check_output(
        ["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),"scope":"Original T23 finite transfers, full four-channel widths. T40 circular properties separate."}

    def run(label, command, cwd, cap):
        start = time.monotonic()
        path = out / (label+".log")
        row = {"name":label,"command":list(map(str, command)),"start_utc":utc(),"cap_seconds":cap}
        try:
            with path.open("w") as log:
                code = subprocess.run(command,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,timeout=cap).returncode
        except subprocess.TimeoutExpired:
            code = 124
        row.update(seconds=time.monotonic()-start,end_utc=utc(),returncode=code)
        receipt["commands"].append(row)
        return code, path.read_text()

    try:
        historical = json.loads((baseline/"result.json").read_bytes())
        finite = next(r for r in historical["jobs"] if r["name"]=="finite-3")
        if finite["solver_status"]!="PASS" or finite["mode"]!="bmc" or finite["depth"]!=36:
            raise ValueError("Missing original BMC36 range baseline")
        model_files = {p.name:sha(p) for p in (emit/"correct").glob("*.sv")}
        if model_files != finite["model_sha256"]:
            raise ValueError("Fresh model differs from the historical finite job")
        parents = [ROOT/p for p in ["hw/ip/dma/formal/DmaFormal.scala","hw/ip/dma/src/main/scala/deadhorse/dma/DmaEngine.scala"]]
        canonical = {p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes().replace(b"\r\n",b"\n")).hexdigest() for p in parents}
        if any(v!=historical["source_sha256"][k] for k,v in canonical.items()):
            raise ValueError("Production or harness identity changed")
        receipt["identity"]={"baseline":sha(baseline/"result.json"),"emitted":model_files,"canonical_lf_sources":canonical,
            "sources":{p.relative_to(ROOT).as_posix():sha(p) for p in [*parents, Path(__file__)]}}
        old=baseline/"finite-3"
        model=out/"model";model.mkdir()
        src=out/"src";src.mkdir()
        for name in model_files:
            shutil.copy(emit/"correct"/name, src/name)
        for name,cwd in [("design.ys",src),("design_prep.ys",model)]:
            path=old/"model"/name
            if sha(path)!=historical["artifact_sha256"]["finite-3/model/"+name]:raise ValueError(name)
            code, _ = run(name,["yosys","-ql",str(model/(name+".log")),str(path)],cwd,120)
            if code:raise ValueError("Could not replay original model preparation")
        il=model/"design_prep.il"
        for artifact in ("design.il","design_prep.il"):
            digest=sha(model/artifact)
            if digest!=historical["artifact_sha256"]["finite-3/model/"+artifact]:
                raise ValueError("Prepared model mismatch: "+artifact)
            receipt["identity"][artifact]=digest
        smt=model/"transition.smt2"
        code,_=run("encode",["yosys","-Q","-p","read_rtlil design_prep.il; hierarchy -smtcheck; formalff -assume; dffunmap; write_smt2 -wires transition.smt2"],model,120)
        if code:raise ValueError("SMT export failed")
        encoded=smt.read_text()
        if re.findall(r"^; yosys-smt2-assert \d+ (.*)$", encoded,re.M)!=[RANGE]:
            raise ValueError("Incorrect obligation")
        receipt["identity"]["transition_smt2"]=sha(smt)
        receipt["original_encoding_assumptions"]=re.findall(r"^; yosys-smt2-assume (.+)$", encoded,re.M)
        # The same guarded assertion, hierarchy integrity and environment constraints
        # as Yosys-SMTBMC. Arbitrary initial indicators on the induction hypothesis
        # allow both the initialized edge and any later edge.
        prefix="(set-logic QF_UFBV)\n"+encoded+invariants()+f"(declare-const s |{TOP}_s|)\n(declare-const nxt |{TOP}_s|)\n(assert (|{TOP}_h| s))\n(assert (|{TOP}_u| s))\n"
        queries={
          "initial":f"(assert (|{TOP}_is| s))\n(assert (|{TOP}_i| s))\n(assert (not (invariant s)))",
          "transition":f"(assert (invariant s))\n(assert (|{TOP}_t| s nxt))\n(assert (not (|{TOP}_is| nxt)))\n(assert (|{TOP}_h| nxt))\n(assert (|{TOP}_u| nxt))\n(assert (not (invariant nxt)))"}
        answers={}
        for label, query in queries.items():
            q=out/(label+".smt2");q.write_text(prefix+query+"\n(check-sat)\n")
            code,log=run(label,["yices-smt2",str(q)],out,120)
            if code==124:answers[label]="timeout"
            elif code==0 and log.strip() in ("unsat","sat","unknown"):answers[label]=log.strip()
            else:raise ValueError("Unexpected solver output: "+log[-250:])
        receipt["obligations"]=answers
        # Inject a single-channel, four-byte permissive end fence, leaving the
        # original address assertion, other channels, and all traffic unrestricted.
        neg=out/"fault-model";shutil.copytree(src,neg)
        rtl=neg/"DmaEngine.sv";raw=rtl.read_bytes()
        guard=b"settings_0_count}} <= 33'h20004000"
        if raw.count(guard)!=1:raise ValueError("Could not identify unique channel-zero end check")
        rtl.write_bytes(raw.replace(guard,guard.replace(b"20004000",b"20004004")))
        original=(baseline/"finite-3.sby").read_text()
        if sha(baseline/"finite-3.sby")!=historical["artifact_sha256"]["finite-3.sby"]:raise ValueError("BMC template identity")
        sby=out/"fault.sby";sby.write_text(original.split("[files]")[0]+"[files]\n"+"\n".join(str(neg/f) for f in sorted(model_files))+"\n")
        if args.reuse_fault:
            prior=args.reuse_fault.resolve()
            prior.relative_to(ROOT / "build")
            if not all((neg/name).read_bytes()==(prior/"fault-model"/name).read_bytes() for name in model_files):
                raise ValueError("Reused mutation differs")
            if (prior/"fault.sby").read_text().split("[files]")[0] != original.split("[files]")[0]:
                raise ValueError("Reused fault script differs")
            fault=prior/"fault"
            code=next(r["returncode"] for r in json.loads((prior/"result.json").read_text())["commands"] if r["name"]=="fault")
        else:
            fault=out/"fault"
            code,_=run("fault",["sby","-d",str(fault),str(sby)],out,125)
        btor=fault/"model/design_btor.btor"
        witness=fault/"engine_0/trace.wit"
        bads=re.findall(r"^\d+ bad \d+ (\S+)", btor.read_text(), re.M)
        if code!=2 or not (fault/"status").read_text().startswith("FAIL") or bads!=[RANGE] or witness.read_text().splitlines()[:2]!=["sat","b0"]:
            raise ValueError("Original assertion did not reject range-fence corruption")
        receipt["fault"]={"corrupt_engine":sha(rtl),"assertion":RANGE,"status":"rejected","model":sha(btor),
            "path":fault.relative_to(ROOT).as_posix(),"witnesses":{p.name:sha(p) for p in (fault/"engine_0").glob("trace*")}}
        receipt["status"]="proved" if all(v=="unsat" for v in answers.values()) else "unresolved"
    finally:
        receipt.update(end_utc=utc(),seconds=time.monotonic()-elapsed)
        (out/"result.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(receipt["status"],answers,flush=True)
    return 0 if receipt["status"]=="proved" else 1


if __name__=="__main__":
    raise SystemExit(main())
