"""Build the external J13 adapter with a verified 32 KiB Nexys base and flight bundle."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PRODUCTS = ROOT / "build"
BITFILE = ROOT / "fpga/nexys-video/bringup/bitfile.py"
sys.path.insert(0, str(HERE.parent / "bench"))
from verify_inputs import digest, snapshot, verify
sys.path.insert(0,str(BITFILE.parent))
from bitfile import publish_bytes, publish_verified_fixture
from release_proof import verify_proof


def inputs(out, bit, fixture, nor):
    dcp = (PRODUCTS / json.loads(bit.with_suffix(".bit.json").read_text())["checkpoint"]).resolve(strict=True)
    if nor is None:
        identity=(fixture/"fixture-id.hex").read_text().strip()
        if not re.fullmatch("[0-9a-f]{32}",identity):
            raise ValueError("Reloadable build requires the canonical 128-bit emitted fixture ID")
        return {"base_bit":bit.relative_to(PRODUCTS).as_posix(),"fixture":fixture.relative_to(PRODUCTS).as_posix(),
                "fixture_id":identity,"snapshot":snapshot(out,dcp,[fixture],reloadable=True)}
    return {"base_bit": bit.relative_to(PRODUCTS).as_posix(),
            "nor": nor.relative_to(PRODUCTS).as_posix(), "fixture": fixture.relative_to(PRODUCTS).as_posix(),
            "snapshot": snapshot(out, dcp, [fixture, nor])}


def verify_and_publish(out,fixture_proof=None,ethernet=None):
    initial = json.loads((out / "gazebo-build-inputs.json").read_text())
    bit, fixture = ((PRODUCTS / initial[k]).resolve(strict=True) for k in ("base_bit", "fixture"))
    nor = (PRODUCTS/initial["nor"]).resolve(strict=True) if "nor" in initial else None
    reloadable = nor is None
    if initial != inputs(out, bit, fixture, nor):
        raise ValueError("Gazebo graft inputs changed during the run")
    base = json.loads(bit.with_suffix(".bit.json").read_text())
    verified = verify(out, PRODUCTS / base["checkpoint"], bit, unified_sram=True,reloadable=reloadable)
    image = out / "flight-bench.bit"
    operation="verify-route" if reloadable else "verify"
    subprocess.run([sys.executable, "-B", str(BITFILE), operation, str(image)], check=True)
    released = json.loads(image.with_suffix(".bit.route.json" if reloadable else ".bit.json").read_text())
    emission={p.name:initial["snapshot"][p.relative_to(PRODUCTS).as_posix()] for p in sorted(fixture.glob("*.sv"))}
    streaming = reloadable or (fixture / "StreamBench.sv").is_file()
    if reloadable:
        proof_path=fixture_proof or (fixture.parent/"result.json")
        proof=verify_proof(proof_path,initial["fixture_id"],emission)
        profile = "gazebo-reloadable-bmi270-crsf-pwm9"
        binding = {"fixture_id":initial["fixture_id"],"main_sram_bytes":32768,"flash_bytes":65536,
                   "cold_reset_timing_sha256":digest(out/"qualification/reload-reset/reset-timing.tsv")}
        pin_args = ["--reloadable"]
    else:
        fw = json.loads((out / "board-app/expected.json").read_text())
        if fw["profile"] != ("gazebo-realtime-crsf500" if streaming else "gazebo-hover-stepped"):
            raise ValueError("Unexpected firmware profile for the Nexys Gazebo fixture")
        profile = "gazebo-stream-bmi270-crsf-pwm9" if streaming else "gazebo-bmi270-pwm9"
        binding = {"main_sram_bytes":fw["main_sram_bytes"],"firmware_flash_sha256":verified["firmware_flash_sha256"]}
        pin_args = ["--stream"] if streaming else []
    audit = Path(tempfile.mkdtemp(prefix="reload-pin-check-",dir=out)) if reloadable else out/"pin-check"
    if not reloadable:
        audit.mkdir()
    with (audit / "pin-check.log").open("w") as log:
        subprocess.run([shutil.which("vivado"), "-mode", "batch", "-source", str(HERE / "verify_pins.tcl"),
                        "-tclargs", str(PRODUCTS / released["checkpoint"]), *pin_args], cwd=audit,
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    if "PASS external SPI, J13 and nine actuator data/enable pairs at routed board boundary" not in (audit / "pin-check.log").read_text().splitlines():
        raise ValueError("Incomplete routed pin qualification")
    if reloadable:
        if "PASS external reloadable flash and two-source cold request at the physical brownout button" not in (audit/"pin-check.log").read_text().splitlines():
            raise ValueError("Incomplete routed reloadable flash qualification")
        if initial != inputs(out,bit,fixture,nor) or verify_proof(proof_path,initial["fixture_id"],emission)!=proof:
            raise ValueError("Reloadable build inputs or proof changed while checking the routed pins")
        publish_bytes(out/"fixture-proof.json",proof)
        publish_bytes(out/"qualified-pin-map.tsv",(audit/"gazebo-pin-map.tsv").read_bytes())
        binding["fixture_proof_sha256"]=digest(out/"fixture-proof.json")
    result = {"schema": 1, "profile": profile, **binding,
              "fixture_emission_sha256":emission,
              "pin_map_sha256": digest(audit / "gazebo-pin-map.tsv"), **released}
    if ethernet is not None:
        if json.loads(proof).get("flight_transport") != "ethernet":
            raise ValueError("Ethernet route requires the UDP physical-pin simulation")
        result["ethernet"] = ethernet
    publish_bytes(out/"gazebo-hil.json",(json.dumps(result,indent=2)+"\n").encode())
    if reloadable:
        publish_verified_fixture(image,released)
        subprocess.run([sys.executable,"-B",str(BITFILE),"verify",str(image)],check=True)


def build(args):
    if args.finalize:
        if not args.reloadable or any((args.firmware,args.nor_emit,args.fixture_emit,args.base_bit)):
            raise ValueError("--finalize uses the immutable reloadable build inputs from --output")
        output=args.output.resolve(strict=True)
        output.relative_to(PRODUCTS)
        if "fixture_id" not in json.loads((output/"gazebo-build-inputs.json").read_bytes()):
            raise ValueError("--finalize requires a reloadable fixture")
        verify_and_publish(output,args.fixture_proof)
        return
    if not args.fixture_emit or not args.base_bit:
        raise ValueError("Building requires --fixture-emit and --base-bit")
    if args.reloadable:
        if args.firmware or args.nor_emit:
            raise ValueError("The normal reloadable build accepts neither --firmware nor --nor-emit. Archival images require --legacy-fixed-firmware.")
    elif not args.firmware or not args.nor_emit:
        raise ValueError("Fixed images require both --firmware and --nor-emit")
    for path in filter(None, (args.firmware, args.nor_emit, args.fixture_emit, args.base_bit, args.output)):
        path.resolve().relative_to(PRODUCTS)
    bit = args.base_bit.resolve(strict=True)
    subprocess.run([sys.executable, "-B", str(BITFILE), "verify", str(bit)], check=True)
    checkpoint = (PRODUCTS / json.loads(bit.with_suffix(".bit.json").read_bytes())["checkpoint"]).resolve(strict=True)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    nor = None
    if not args.reloadable:
        nor = args.nor_emit.resolve(strict=True)
        fw = args.firmware.resolve(strict=True)
        app = out / "board-app"
        app.mkdir()
        for name in ("slot-a.flash", "expected.json", "app.elf"):
            shutil.copyfile(fw / "board-app" / name, app / name)
        shutil.copyfile(fw / "bench-nor.hex", out / "bench-nor.hex")
    (out / "gazebo-build-inputs.json").write_text(json.dumps(inputs(out, bit, args.fixture_emit.resolve(),nor), indent=2) + "\n")
    with (out / "implementation.log").open("w") as log:
        tool = shutil.which("vivado") or shutil.which("vivado.bat")
        if not tool:
            raise RuntimeError("Vivado is required to build the Nexys adapter")
        subprocess.run([tool, "-mode", "batch", "-source", str(HERE / "graft.tcl"),
                        "-tclargs", str(nor) if nor else "-", str(checkpoint),
                        str(bit), str(args.fixture_emit.resolve()), "--reloadable" if args.reloadable else "--legacy-fixed-firmware"],
                       cwd=out, stdout=log, stderr=subprocess.STDOUT, check=True)
    intermediate="flight-bench.bit.route.json" if args.reloadable else "flight-bench.bit.json"
    if not (out / intermediate).is_file():
        details = (out / "implementation.log").read_text().splitlines()
        failure = next((s for s in reversed(details) if s.startswith(("FPGA qualification failed:", "ERROR:", "Unsafe fixture RAM control:"))),
                       "Vivado did not publish a qualified bitstream")
        raise RuntimeError(f"{failure} (see {out / 'implementation.log'})")
    verify_and_publish(out,args.fixture_proof)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("firmware", "nor-emit"):
        parser.add_argument("--" + name, type=Path)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--reloadable",dest="reloadable",action="store_true",help="normal fixture with empty volatile application flash (default)")
    mode.add_argument("--legacy-fixed-firmware",dest="reloadable",action="store_false",help="reproduce a nonshipping archival fixed-image bench profile")
    parser.set_defaults(reloadable=True)
    parser.add_argument("--fixture-proof",type=Path,help="independently tested identical fixture's result.json; defaults to the emitting run")
    parser.add_argument("--finalize",action="store_true",help="bind a pending qualified route to its verified fixture proof and publish")
    for name in ("fixture-emit", "base-bit"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--output",type=Path,required=True)
    build(parser.parse_args())
