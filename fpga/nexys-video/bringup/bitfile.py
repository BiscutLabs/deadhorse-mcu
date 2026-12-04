"""Bind a volatile FPGA image to its routed checkpoint and qualification result."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile


PRODUCTS = Path(__file__).resolve().parents[3] / "build"
RELOADABLE = "gazebo-reloadable-bmi270-crsf-pwm9"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def record(bit, dcp):
    bit.relative_to(PRODUCTS)
    relative = dcp.relative_to(PRODUCTS)
    qualification = bit.parent / "qualification" / "result.json"
    result = json.loads(qualification.read_text())
    inputs=bit.parent/"gazebo-build-inputs.json"
    if ((bit.parent/"qualification/reload-reset").exists() or
            (inputs.is_file() and "fixture_id" in json.loads(inputs.read_bytes()))):
        if result.get("required_fixture_release")!=RELOADABLE:
            raise ValueError("Reloadable checkpoint lacks its required fixture-release classification")
    if (result["errors"] or result["unwaived"] or
            set(result["counts"]) != {"sram", "por", "interfaces", "control", "roots"} or
            any(count <= 0 for count in result["counts"].values())):
        raise ValueError("Physical qualification is incomplete")
    checkpoint_sha = digest(dcp)
    if checkpoint_sha != result["checkpoint_sha256"]:
        raise ValueError("Checkpoint does not match physical qualification")
    data = {"bitstream": bit.name, "bitstream_sha256": digest(bit),
            "checkpoint": relative.as_posix(), "checkpoint_sha256": checkpoint_sha,
            "qualification_sha256": digest(qualification)}
    if "required_fixture_release" in result:
        if result["required_fixture_release"] != RELOADABLE:
            raise ValueError("Unknown required fixture release")
        data["required_fixture_release"]=RELOADABLE
    return data


def publish_bytes(path, content):
    """Expose a complete immutable file. Concurrent/retried identical releases agree."""
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:
        temp=Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink()
            raise
    try:
        try:
            os.link(temp,path)
        except FileExistsError:
            if path.read_bytes()!=content:
                raise ValueError(f"Conflicting published artifact {path}")
    finally:
        temp.unlink()


def deployment_record(bit, route):
    if "required_fixture_release" not in route:
        return route
    sidecar=bit.parent/"gazebo-hil.json"
    release=json.loads(sidecar.read_bytes())
    if (any(release.get(k)!=v for k,v in route.items()) or release.get("profile")!=RELOADABLE or
            release.get("flash_bytes")!=65536 or release.get("main_sram_bytes")!=32768 or
            "firmware_flash_sha256" in release):
        raise ValueError("Incomplete or mismatched reloadable fixture release")
    for name,key in (("fixture-proof.json","fixture_proof_sha256"),("qualified-pin-map.tsv","pin_map_sha256"),
                     ("qualification/reload-reset/reset-timing.tsv","cold_reset_timing_sha256")):
        if digest(bit.parent/name)!=release.get(key):
            raise ValueError("Reloadable fixture evidence changed: "+name)
    proof=json.loads((bit.parent/"fixture-proof.json").read_bytes())
    if (proof.get("status")!="passed" or proof.get("fixture_id")!=release.get("fixture_id") or
            not proof.get("fixture_emission_sha256") or proof["fixture_emission_sha256"]!=release.get("fixture_emission_sha256")):
        raise ValueError("Reloadable pin/formal proof mismatch")
    return {**route,"fixture_release_sha256":digest(sidecar)}


def publish_verified_fixture(bit,route):
    if record(bit,(PRODUCTS/route["checkpoint"]).resolve(strict=True))!=route or route.get("required_fixture_release")!=RELOADABLE:
        raise ValueError("Reloadable route changed during release")
    data=deployment_record(bit,route)
    publish_bytes(bit.with_suffix(".bit.json"),(json.dumps(data,indent=2)+"\n").encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    publish = sub.add_parser("publish")
    publish.add_argument("bitstream", type=Path)
    publish.add_argument("checkpoint", type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("bitstream", type=Path)
    sub.add_parser("verify-route").add_argument("bitstream",type=Path)
    args = parser.parse_args()
    bit = args.bitstream.resolve(strict=True)
    if bit.suffix != ".bit" or not bit.stat().st_size:
        raise ValueError("Expected a nonempty Vivado bitstream")
    receipt = bit.with_suffix(".bit.json")
    if args.operation == "publish":
        data = record(bit, args.checkpoint.resolve(strict=True))
        target=bit.with_suffix(".bit.route.json") if "required_fixture_release" in data else receipt
        publish_bytes(target,(json.dumps(data,indent=2)+"\n").encode())
    elif args.operation=="verify-route":
        route=json.loads(bit.with_suffix(".bit.route.json").read_bytes())
        data=record(bit,(PRODUCTS/route["checkpoint"]).resolve(strict=True))
        if route!=data or data.get("required_fixture_release")!=RELOADABLE:
            raise ValueError("Expected an immutable route-only reloadable fixture receipt")
    else:
        if not receipt.is_file() and bit.with_suffix(".bit.route.json").exists():
            raise ValueError("The route is qualified; the reloadable fixture proof and pin release are still required for programming")
        data = json.loads(receipt.read_text())
        route=record(bit,(PRODUCTS/data["checkpoint"]).resolve(strict=True))
        if data != deployment_record(bit,route):
            raise ValueError("Bitstream or qualification changed since release")
    print(f"Qualified bitstream SHA-256 {data['bitstream_sha256']}")


if __name__ == "__main__":
    main()
