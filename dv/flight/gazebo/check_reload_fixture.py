"""Full-image UART and SPI pin simulation plus the reduced loader-control proof."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import zlib

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(ROOT/"tools"))
from formal import validate_job

TOP="ReloadableStreamBench"
FORMAL_TOP="BenchImageLoader"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def emitted(folder):
    files=sorted(folder.glob("*.sv"))
    if not files:
        raise ValueError("empty fixture emission: "+str(folder))
    return {p.name:digest(p) for p in files}


def run(out,candidate=None,ethernet=False):
    out=out.resolve()
    out.relative_to(ROOT/"build")
    out.mkdir(parents=True,exist_ok=False)
    sources=[HERE.parent/"bench/BenchNor.scala",HERE/"StreamBench.scala",HERE/"ReloadableStreamBench.scala"]
    def command(label,argv,check=True):
        before=time.monotonic()
        with (out/f"{label}.log").open("w") as log:
            r=subprocess.run(argv,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        if check and r.returncode:
            raise RuntimeError(f"{label} exited {r.returncode}; see {out}/{label}.log")
        return dict(argv=list(map(str,argv)),exit=r.returncode,seconds=time.monotonic()-before)

    result=dict(status="failed",commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
                assumptions=["Formal reset constrained high at step 0 and low at step 1; commands, payload, RAM readback and later resets arbitrary."],
                formal_scope=dict(blocks=2,bytes_per_block=16,guard_clocks=3,
                    invariants=["counter bounded by capacity", "write enable requires held, accepting, in-order block",
                                "write phase requires held, accepting, in-order block",
                                "released application is installed, complete and closed to staging",
                                "installed image is complete", "boot guard holds reset over a complete eligible image"],
                    covers=["physical write strobe","application out of reset"],
                    mutation="write strobe at idle on an arbitrary WRITE request"),
                runs={},source_sha256={})
    try:
        network_checks = [HERE/"ethernet/fixture_checks.hh"] if ethernet else []
        for path in [*sources,HERE/"reload_test.cpp",HERE/"reload_nor_test.cpp",Path(__file__),*network_checks]:
            result["source_sha256"][path.relative_to(ROOT).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
        inputs=", ".join(f'file("{p}")' for p in sources)
        result["runs"]["emit"]=command("emit",[sys.executable,"tools/sbt.py",
            f"set hw / Test / unmanagedSources ++= Seq({inputs})",
            f"hw/Test/runMain deadhorse.flight.Emit{TOP} {out}/emit" + (" --ethernet" if ethernet else ""),
            f"hw/Test/runMain deadhorse.flight.EmitBenchImageFormal {out}/formal"])
        need_id=(out/"emit/fixture-id.hex").read_text().strip().lower()
        tag = b"gazebo-ethernet-flight-v1" if ethernet else b""
        fixture_id=hashlib.sha256(b"".join(p.read_bytes() for p in sources) + tag).digest()[:16]
        if ethernet:
            result["flight_transport"]="ethernet"
        if need_id!=fixture_id.hex(): raise ValueError("emitted fixture identification differs from source digest")
        for path in sources:
            if result["source_sha256"][path.relative_to(ROOT).as_posix()]!=hashlib.sha256(path.read_bytes()).hexdigest():
                raise RuntimeError("fixture source changed during emission: "+str(path))
        (out/"fixture-id.bin").write_bytes(fixture_id)
        result["fixture_id"]=need_id
        pin_rtl=out/"emit"
        design=emitted(pin_rtl)
        if candidate:
            candidate=candidate.resolve(strict=True)
            candidate.relative_to(ROOT/"build")
            if (candidate/"fixture-id.hex").read_text().strip()!=need_id or design!=emitted(candidate):
                raise ValueError("candidate differs from fresh full-size fixture emission")
            pin_rtl=candidate
            result["candidate"]=candidate.relative_to(ROOT).as_posix()
        formal_digests={v:emitted(out/"formal"/v) for v in ("normal","corrupt")}
        result["fixture_emission_sha256"]=design
        result["formal_emission_sha256"]=formal_digests
        image=hashlib.shake_256(b"Deadhorse 64 KiB runtime NOR independent pin reference v1").digest(65536)
        (out/"reference.bin").write_bytes(image)
        result["image_sha256"]=hashlib.sha256(image).hexdigest()
        result["image_crc32"]=f"{zlib.crc32(image):08x}"

        def pins():
            mdir=out/"verilated"
            pin_source=HERE/"reload_test.cpp"
            pin_digest=hashlib.sha256(pin_source.read_bytes()).hexdigest()
            build=command("verilate",["verilator","-Wno-fatal","--cc","--exe","--build","-j","3",
                "--top-module",TOP,"--Mdir",mdir,*(["-CFLAGS","-DBENCH_ETHERNET"] if ethernet else []),
                f"-I{pin_rtl}",pin_rtl/(TOP+".sv"),HERE/"reload_test.cpp"])
            checked=command("pins",[mdir/("V"+TOP),out/"reference.bin",out/"fixture-id.bin"])
            if f"CRC32={result['image_crc32']}" not in (out/"pins.log").read_text():
                raise ValueError("independent Python CRC32 differs from complete pin campaign")
            if ethernet and "PASS UDP epoch binding, framing, backpressure, flash isolation, IMU/RC replay and STOP" not in (out/"pins.log").read_text().splitlines():
                raise ValueError("missing UDP fixture pin checks")
            if pin_digest!=hashlib.sha256(pin_source.read_bytes()).hexdigest():
                raise RuntimeError("pin checker changed during compile or simulation")
            checked["driver_sha256"]=pin_digest
            return dict(verilate=build,pins=checked)

        def proof(label,mode,variant):
            sources=sorted((out/"formal"/variant).glob("*.sv"))
            if not sources: raise ValueError(f"missing emitted formal variant {variant}")
            plan=out/(label+".sby")
            engine="abc pdr" if mode=="prove" else "smtbmc bitwuzla"
            plan.write_text("\n".join(["[options]","mode "+mode,"depth 64","timeout 120",
                "[engines]",engine,"[script]",f"read_slang --top {FORMAL_TOP} "+" ".join(p.name for p in sources),
                f"prep -top {FORMAL_TOP} -flatten","fminit -seq reset 1,0","async2sync","chformal -lower",
                "select -assert-count 6 t:$assert","select -assert-count 2 t:$cover","[files]",*map(str,sources),""]))
            job=out/label
            checked=command(label,["sby","-d",job,plan],False)
            status=(job/"status").read_text().split()[0]
            validate_job(job,"negative" if variant=="corrupt" else mode,checked["exit"],status)
            return {label:dict(**checked,engine=engine,formal_status=status)}

        def nor_range():
            model=out/"nor-verilated"
            result["runs"]["nor-build"]=command("nor-build",["verilator","-Wno-fatal","--cc","--exe",
                "--build","-j","3","--top-module","BenchNor","--Mdir",model,f"-I{pin_rtl}",
                pin_rtl/"BenchNor.sv",HERE/"reload_nor_test.cpp"])
            result["runs"]["nor-bounds"]=command("nor-bounds",[model/"VBenchNor"])

        with ThreadPoolExecutor(max_workers=2) as workers:
            pin_job=workers.submit(pins)
            nor_range()
            for label,mode,variant in (("negative","bmc","corrupt"),("cover","cover","normal"),
                                       ("prove","prove","normal")):
                result["runs"].update(proof(label,mode,variant))
            result["runs"].update(pin_job.result())
        if design!=emitted(pin_rtl) or design!=emitted(out/"emit") or any(
            formal_digests[v]!=emitted(out/"formal"/v) for v in formal_digests):
            raise RuntimeError("emitted verification DUT changed while tests were running")
        if any(digest(ROOT/path)!=sha for path,sha in result["source_sha256"].items()):
            raise RuntimeError("verification source changed during the run")
        evidence=[out/n for n in ("pins.log","nor-bounds.log","prove/status","cover/status",
                                  "negative/status","prove/logfile.txt","cover/logfile.txt","negative/logfile.txt")]
        for label in ("negative","cover"):
            evidence.extend(sorted((out/label).glob("engine_*/trace*.vcd")))
        result["evidence_sha256"]={p.relative_to(out).as_posix():digest(p) for p in evidence}
        result["status"]="passed"
    except Exception as exc:
        result["error"]=str(exc)
    (out/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
    return result["status"]=="passed"


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--candidate",type=Path,help="existing complete emission to compare and run at the pins")
    parser.add_argument("--ethernet", action="store_true", help="also exercise the external datagram interface")
    args=parser.parse_args()
    raise SystemExit(0 if run(args.output,args.candidate,args.ethernet) else 1)
