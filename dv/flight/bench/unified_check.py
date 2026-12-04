"""Verify the 32 KiB FPGA geometry on the compiled SoC with actual ROM boot."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import zlib

from stream_run import inspect_stream

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from io_measure import ROOT, peer_link_command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "app", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    model, app, out = (p.resolve() for p in (args.model, args.app, args.output))
    for p in (model, app, out):
        p.relative_to(ROOT/"build")
    out.mkdir(parents=True, exist_ok=False)
    app = app/"board-app"
    expected = json.loads((app/"expected.json").read_bytes())
    native = (app/"native-control.u32le").read_bytes()
    frames = expected["stream_frames"]
    if expected["sram_layout"] != "unified" or not 6 <= frames <= 1024:
        raise ValueError("short unified FPGA SRAM image required")
    syms = {p[2]:p[0] for line in (app/"symbols").read_text().splitlines() if len(p:=line.split())==3}
    peer = out/"peer"
    source = HERE/"serial_peer.cpp"
    subprocess.run(peer_link_command(model, source, peer), check=True)
    image = (app/"slot-a.flash").read_bytes()
    if hashlib.sha256(image).hexdigest() != expected["sha256"]:
        raise ValueError("test image hash")
    damaged = bytearray(image)
    slot = struct.unpack_from("<I", image, 16)[0]
    # Change only the AUIPC immediate. Recalculate both ABI CRCs so the
    # bad result has to reach the host through the running upper function.
    at = slot+256+0x4008
    if struct.unpack_from("<I", damaged, at)[0] != 0x00000297:
        raise ValueError("unexpected upper function entry")
    damaged[at+1] ^= 0x10
    size = struct.unpack_from("<I", image, slot+16)[0]
    struct.pack_into("<I", damaged, slot+24, zlib.crc32(damaged[slot+256:slot+256+size]))
    struct.pack_into("<I", damaged, slot+88, zlib.crc32(damaged[slot:slot+88]))
    (out/"wrong-upper.flash").write_bytes(damaged)
    result = dict(status="failed", commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                  flash_sha256=expected["sha256"], model_sha256=hashlib.sha256((model/"obj/VFlightIoProbe__ALL.a").read_bytes()).hexdigest(), cases={})
    try:
        for name in ("normal", "wrong-upper", "changed-spi"):
            rom = out/"wrong-upper.flash" if name=="wrong-upper" else app/"slot-a.flash"
            wire = out/(name+".wire")
            mode = "unified-rx-fault" if name=="changed-spi" else "unified"
            proc = subprocess.run([peer, rom, syms["get_byte"], syms["f01_fault"], wire, str(frames), mode],
                                  capture_output=True, text=True)
            (out/(name+".log")).write_text(proc.stdout+proc.stderr)
            if name=="changed-spi":
                if (proc.returncode!=1 or f"fault at {int(syms['f01_fault'],16):x} " not in proc.stderr
                        or "firmware rejected completed altered DMA transfer" not in proc.stderr):
                    raise ValueError("firmware failed to detect differing FIFO and DMA reads")
                result["cases"][name] = "firmware data check detected the changed response"
                continue
            proc.check_returncode()
            try:
                decoded = inspect_stream(wire, expected, 0xbc438201, native)
            except ValueError as error:
                if name!="wrong-upper" or "upper instruction" not in str(error):
                    raise
                result["cases"][name] = "host detected the changed upper instruction"
                continue
            if name!="normal" or not decoded["control_meets_deadline"] or not decoded["spi_upper_bound_meets_deadline"]:
                raise ValueError(f"unexpected result for {name}")
            hash_value = 2166136261
            for i in range(16):
                hash_value = (hash_value ^ ((0xa9+37*i)&255))*16777619 & 0xffffffff
            if decoded["spi_reference_fnv"] != hash_value:
                raise ValueError("independent input differs from the FIFO and upper SRAM payload")
            result["cases"][name] = decoded
        result["status"]="pass"
    finally:
        (out/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result["cases"],indent=2))


if __name__ == "__main__":
    main()
