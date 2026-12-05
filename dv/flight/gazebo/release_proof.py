"""Match the independent loader proof and pin simulation to the synthesis input."""
import hashlib
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
BUILD=ROOT/"build"
DESIGN=("dv/flight/bench/BenchNor.scala","dv/flight/gazebo/StreamBench.scala",
        "dv/flight/gazebo/ReloadableStreamBench.scala")
TESTS=("dv/flight/gazebo/reload_test.cpp","dv/flight/gazebo/reload_nor_test.cpp",
       "dv/flight/gazebo/check_reload_fixture.py")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def verify_proof(path,fixture_id,emission):
    path=path.resolve(strict=True)
    path.relative_to(BUILD)
    folder=path.parent
    content=path.read_bytes()
    proof=json.loads(content)
    network = proof.get("flight_transport") == "ethernet"
    tag = b"gazebo-ethernet-flight-v1" if network else b""
    identity=hashlib.sha256(b"".join((ROOT/name).read_bytes() for name in DESIGN)+tag).hexdigest()[:32]
    extra = ("dv/flight/gazebo/ethernet/fixture_checks.hh",) if network else ()
    sources={name:digest(ROOT/name) for name in (*DESIGN,*TESTS,*extra)}
    if network and "PASS UDP epoch binding, framing, backpressure, flash isolation, IMU/RC replay and STOP" not in (folder/"pins.log").read_text().splitlines():
        raise ValueError("missing Ethernet transport evidence")
    if (proof.get("status")!="passed" or proof.get("fixture_id")!=fixture_id or identity!=fixture_id or
            proof.get("source_sha256")!=sources or proof.get("fixture_emission_sha256")!=emission or
            {f.name:digest(f) for f in (folder/"emit").glob("*.sv")}!=emission):
        raise ValueError("Loader proof differs from the canonical design, tests or synthesis emission")
    formal={variant:{f.name:digest(f) for f in (folder/"formal"/variant).glob("*.sv")}
            for variant in ("normal","corrupt")}
    if not all(formal.values()) or formal!=proof.get("formal_emission_sha256"):
        raise ValueError("Formal DUT or its negative control differs from the proof")
    runs=proof["runs"]
    positive=("emit","verilate","pins","nor-build","nor-bounds","prove","cover")
    if (any(runs.get(k,{}).get("exit")!=0 for k in positive) or
            any(runs[k].get("formal_status")!="PASS" for k in ("prove","cover")) or
            runs.get("negative",{}).get("formal_status")!="FAIL" or runs["negative"].get("exit")!=2):
        raise ValueError("Incomplete loader pin/formal acceptance")
    evidence=proof["evidence_sha256"]
    required={"pins.log","nor-bounds.log",*(f"{job}/{name}" for job in ("prove","cover","negative")
                                            for name in ("status","logfile.txt"))}
    if not required.issubset(evidence):
        raise ValueError("Missing loader evidence")
    for job in ("negative","cover"):
        witnesses=list((folder/job).glob("engine_*/trace*.vcd"))
        if len(witnesses)<(2 if job=="cover" else 1) or any(f.relative_to(folder).as_posix() not in evidence or f.stat().st_size==0 for f in witnesses):
            raise ValueError("Missing formal witness for "+job)
    for name,sha in evidence.items():
        f=(folder/name).resolve(strict=True)
        f.relative_to(folder)
        if digest(f)!=sha:
            raise ValueError("Loader proof evidence changed: "+name)
    for job,status in (("prove","PASS"),("cover","PASS"),("negative","FAIL")):
        if (folder/job/"status").read_text().split()[0]!=status:
            raise ValueError("Loader formal job status changed: "+job)
    pin_result=("PASS 65536 bytes, 4096 CRC-checked UART writes, 4096 UART reads, "
                "16384 SPI word reads, two releases, CRC32="+proof["image_crc32"])
    bounds="PASS SPI opcode 03 at 12 high addresses returned ffffffff; each stored low alias returned its non-erased marker."
    if (pin_result not in (folder/"pins.log").read_text().splitlines() or
            not any(s.startswith(bounds) for s in (folder/"nor-bounds.log").read_text().splitlines())):
        raise ValueError("Loader pin or NOR range evidence missing")
    return content
