"""Run a paired firmware challenge through the T46 package pads and board NOR."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time

DV = Path(__file__).resolve().parent
ROOT = DV.parents[2]
sys.path.insert(0, str(ROOT / "dv/soc/boot"))
from image import bundle, flash

CASES = {
    "cold": ("primary", "d513940a"),
    "backup": ("backup", "e4b79531"),
    "cold-stale": ("backup", "bc8ae39f"),
    "cold-wrong": ("wrong", "cde3a107"),
    "backup-stale": ("primary", "ed3ac18b"),
}
KEYS = {"primary": 0xae2387d1, "backup": 0x156c0bc6, "wrong": 0xae2387d0}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def build_image(out, name, arch, abi, addr, sources, defines):
    linker = out / (name + ".ld")
    linker.write_text(f"ENTRY(_start)\nSECTIONS {{ . = {addr:#x}; .text : {{ *(.start) *(.text.start) *(.text*) }} }}\n")
    elf = out / (name + ".elf")
    subprocess.run(["riscv64-unknown-elf-gcc", "-march=" + arch, "-mabi=" + abi,
                    "-nostdlib", "-Wl,--no-relax,-T," + str(linker), *defines, *sources,
                    "-o", elf], check=True)
    raw = out / (name + ".bin")
    subprocess.run(["riscv64-unknown-elf-objcopy", "-O", "binary", elf, raw], check=True)
    image = raw.read_bytes()
    return image + bytes(-len(image) % 4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulation", default="build/t46/final-primary/simulation", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 6), default=1)
    args = parser.parse_args()
    sim, out = args.simulation.resolve(), args.output.resolve()
    out.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    obj = sim / "obj"
    started = time.monotonic()
    parent = json.loads((sim / "result.json").read_bytes())
    objects = ["VPadBootTest__ALL.a", "verilated.o", "verilated_threads.o", "verilated_timing.o"]
    bindings = {}
    for name in objects + ["VPadBootTest.h"]:
        digest = sha((obj / name).read_bytes())
        if parent["artifact_sha256"].get("obj/" + name) != digest:
            raise ValueError(f"T46 archived model object identity mismatch: {name}")
        bindings[name] = digest
    perf = build_image(out, "perf", "rv32imc_zicsr", "ilp32", 0x20000000,
                       [DV / "pad_challenge_perf.S", DV / "pad_e2e.S"],
                       ["-DGPIO_BASE=0x40012000", "-DUSB_BASE=0x40040800"])
    symbols = subprocess.check_output(["riscv64-unknown-elf-nm", "-n", out / "perf.elf"], text=True)
    if "20000000 T challenge_entry" not in symbols:
        raise ValueError("Challenge is not the ROM entry")
    lite = {kind: build_image(out, kind, "rv32e_zicsr", "ilp32e", 0x30000000,
                              [DV / "pad_challenge_lite.S"], ["-DIMAGE_WORD=" + hex(word)])
            for kind, word in KEYS.items()}
    if len(lite["wrong"]) != len(lite["primary"]) or sum(
            (x ^ y).bit_count() for x, y in zip(lite["primary"], lite["wrong"])) != 1:
        raise ValueError("Wrong-image control must differ by exactly one instruction bit")
    inc = "/opt/oss-cad-suite/share/verilator/include"
    host = out / "pad-challenge"
    subprocess.run(["c++", "-std=c++20", "-O2", "-DT45_PAD_APPLICATION", "-DPAD_LITE_CHALLENGE",
                    "-I" + str(obj), "-I" + inc, "-I" + inc + "/vltstd",
                    "-I" + str(ROOT / "dv/soc/boot"), DV / "pad_boot.cpp",
                    *[obj / o for o in objects], "-pthread", "-latomic", "-o", host], check=True)

    def simulate(item):
        name, (loaded, nonce) = item
        backup = name.startswith("backup")
        image = flash({1: bundle(perf, lite[loaded], start_lite=True)})
        start = struct.unpack_from("<I", image, 16)[0] + 256
        if image[start:start+len(perf)+len(lite[loaded])] != perf + lite[loaded]:
            raise ValueError("Payload extents differ from expected committed slot")
        path = out / (name + ".flash")
        path.write_bytes(image)
        env = dict(os.environ, PLAN06_NONCE=nonce, PERF_ADDR=str(start), PERF_LEN=str(len(perf)),
                   LITE_ADDR=str(start + len(perf)), LITE_LEN=str(len(lite[loaded])))
        command = [str(host), str(sim / "request.bin"), str(out / "unused"), "0", "0",
                   str(int(backup)), "low", "application", str(path)]
        begin = time.monotonic()
        p = subprocess.run(command, cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=600)
        seconds = time.monotonic() - begin
        (out / (name + ".log")).write_text(p.stdout)
        line = re.search(r"^DUAL NONCE source=(\d) challenge=([0-9a-f]+) response=([0-9a-f]+) expected=([0-9a-f]+)$",
                         p.stdout, re.M)
        n = int(nonce, 16)
        rotate = ((n << 7) | (n >> 25)) & 0xffffffff
        correct = KEYS["backup" if backup else "primary"]
        expected = [int(backup), n, rotate ^ KEYS[loaded], rotate ^ correct]
        positive = KEYS[loaded] == correct
        if not line or [int(v, 16) for v in line.groups()] != expected or (
                p.returncode != (0 if positive else 1) or
                "PACKAGE QSPI complete_payloads=2" not in p.stdout.splitlines() or
                ("PACKAGE CHALLENGE PASS" in p.stdout) != positive or
                ("Lite challenge mismatch, valid flash read alone cannot pass" in p.stdout.splitlines()) == positive):
            raise ValueError(f"{name}: unexpected package response; see {name}.log")
        return {"case": name, "loaded_lite": loaded, "image_sha256": sha(image),
                "lite_sha256": sha(lite[loaded]), "nonce": nonce, "response": line[3],
                "expected": line[4], "returncode": p.returncode, "seconds": seconds,
                "command": command, "log_sha256": sha((out / (name + ".log")).read_bytes())}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        cases = list(pool.map(simulate, CASES.items()))
    sources = [Path(__file__), DV / "pad_challenge.hpp", DV / "pad_challenge_lite.S",
               DV / "pad_challenge_perf.S", DV / "pad_e2e.S", DV / "pad_boot.cpp",
               DV / "pad_e2e.hpp", ROOT / "dv/soc/boot/nor.hpp", ROOT / "dv/soc/boot/image.py"]
    receipt = {"scope": "Functional T46 production-package model, physical pad stimulus. No routed SDF.",
               "status": "pass", "seconds": time.monotonic()-started, "archive_objects": bindings,
               "parent_receipt_sha256": sha((sim / "result.json").read_bytes()),
               "source_sha256": {p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in sources},
               "performance_sha256": sha(perf), "host_sha256": sha(host.read_bytes()), "cases": cases}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print("PASS: primary and backup challenges, both stale controls and one wrong instruction bit")


if __name__ == "__main__":
    main()
