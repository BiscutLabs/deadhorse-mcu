"""Build and qualify an optional UDP overlay on an independently released Nexys base."""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from build_board import BITFILE, PRODUCTS, digest, inputs, verify, verify_and_publish, verify_proof
from boundary import chip_digest


def verified_guide(bit, base, checkpoint):
    subprocess.run([sys.executable, "-B", str(BITFILE), "verify", str(bit)], check=True)
    receipt = json.loads(bit.with_suffix(".bit.json").read_bytes())
    hil = json.loads((bit.parent / "gazebo-hil.json").read_bytes())
    source = json.loads((bit.parent / "gazebo-build-inputs.json").read_bytes())
    guide = (PRODUCTS / receipt["checkpoint"]).resolve(strict=True)
    guide.relative_to(PRODUCTS)
    if (hil["profile"] != "gazebo-reloadable-bmi270-crsf-pwm9" or "ethernet" in hil
            or source["base_bit"] != base.relative_to(PRODUCTS).as_posix()
            or source["snapshot"].get(checkpoint.relative_to(PRODUCTS).as_posix()) != digest(checkpoint)
            or digest(guide) != receipt["checkpoint_sha256"]):
        raise ValueError("expected a qualified UART guide built on the same FPGA base")
    return guide, {"bitstream_sha256": digest(bit), "checkpoint_sha256": digest(guide)}


def build(base, guide_bit, endpoint, proof, out):
    for path in (base, guide_bit, endpoint, proof, out):
        path.relative_to(PRODUCTS)
    out.mkdir(parents=True, exist_ok=False)
    fixture = proof.parent / "emit"
    checkpoint = PRODUCTS / json.loads(base.with_suffix(".bit.json").read_bytes())["checkpoint"]
    design = inputs(out, base, fixture, None)
    release = verify(out, checkpoint, base, unified_sram=True, reloadable=True)
    guide, guide_hashes = verified_guide(guide_bit, base, checkpoint)
    emission = {p.name: digest(p) for p in fixture.glob("*.sv")}
    proof_bytes = verify_proof(proof, design["fixture_id"], emission)
    if json.loads(proof_bytes).get("flight_transport") != "ethernet":
        raise ValueError("supply the Ethernet fixture proof")
    config = json.loads((endpoint / "endpoint.json").read_bytes())
    if digest(endpoint / "GazeboEthernet.v") != config["rtl_sha256"]:
        raise ValueError("endpoint emission differs from its receipt")
    (out / "gazebo-build-inputs.json").write_text(json.dumps(design, indent=2) + "\n")
    tool = shutil.which("vivado.bat") or shutil.which("vivado")
    if not tool:
        raise RuntimeError("Vivado is required")
    def vivado(label, script, *args):
        with (out / f"{label}.log").open("x") as log:
            subprocess.run([tool, "-mode", "batch", "-nojournal", "-nolog", "-source",
                            str(HERE / script), "-tclargs", *map(str, args)], cwd=out,
                           stdout=log, stderr=subprocess.STDOUT, check=True)
    vivado("synth-network", "synth.tcl", "ethernet", endpoint, "network.dcp")
    vivado("synth-fixture", "synth.tcl", "fixture", fixture, "gazebo-peer.dcp")
    vivado("route", "route.tcl", checkpoint, out / "network.dcp", guide)
    before, after = (chip_digest(out / p) for p in ("core-before.v", "core-after.v"))
    if before != after:
        raise ValueError("production core differs across the overlay")
    vivado("qualification", "qualify.tcl", out / "ethernet-routed.dcp")
    if (release != verify(out, checkpoint, base, unified_sram=True, reloadable=True) or
            design != inputs(out, base, fixture, None) or digest(endpoint / "GazeboEthernet.v") != config["rtl_sha256"] or
            verify_proof(proof, design["fixture_id"], emission) != proof_bytes or
            verified_guide(guide_bit, base, checkpoint) != (guide, guide_hashes)):
        raise ValueError("inputs changed during the build")
    verify_and_publish(out, proof, ethernet={**config, "chip_core_sha256": after,
                                             "placement_guide": guide_hashes})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base-bit", "guide-bit", "endpoint", "proof", "output"):
        parser.add_argument("--"+name, required=True, type=Path)
    args = parser.parse_args()
    build(*(p.resolve() for p in (args.base_bit, args.guide_bit, args.endpoint, args.proof, args.output)))
