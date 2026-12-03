"""Bind a volatile FPGA image to its routed checkpoint and qualification result."""
import argparse
import hashlib
import json
from pathlib import Path


PRODUCTS = Path(__file__).resolve().parents[3] / "build"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def record(bit, dcp):
    bit.relative_to(PRODUCTS)
    relative = dcp.relative_to(PRODUCTS)
    qualification = bit.parent / "qualification" / "result.json"
    result = json.loads(qualification.read_text())
    if (result["errors"] or result["unwaived"] or
            set(result["counts"]) != {"sram", "por", "interfaces", "control", "roots"} or
            any(count <= 0 for count in result["counts"].values())):
        raise ValueError("Physical qualification is incomplete")
    checkpoint_sha = digest(dcp)
    if checkpoint_sha != result["checkpoint_sha256"]:
        raise ValueError("Checkpoint does not match physical qualification")
    return {"bitstream": bit.name, "bitstream_sha256": digest(bit),
            "checkpoint": relative.as_posix(), "checkpoint_sha256": checkpoint_sha,
            "qualification_sha256": digest(qualification)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    publish = sub.add_parser("publish")
    publish.add_argument("bitstream", type=Path)
    publish.add_argument("checkpoint", type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("bitstream", type=Path)
    args = parser.parse_args()
    bit = args.bitstream.resolve(strict=True)
    if bit.suffix != ".bit" or not bit.stat().st_size:
        raise ValueError("Expected a nonempty Vivado bitstream")
    receipt = bit.with_suffix(".bit.json")
    if args.operation == "publish":
        data = record(bit, args.checkpoint.resolve(strict=True))
        with receipt.open("x") as stream:
            json.dump(data, stream, indent=2)
            stream.write("\n")
    else:
        data = json.loads(receipt.read_text())
        if data != record(bit, (PRODUCTS / data["checkpoint"]).resolve(strict=True)):
            raise ValueError("Bitstream or qualification changed since release")
    print(f"Qualified bitstream SHA-256 {data['bitstream_sha256']}")


if __name__ == "__main__":
    main()
