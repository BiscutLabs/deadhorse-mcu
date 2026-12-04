"""Measure cold access on the F01 production RTL model and modeled SPI NOR."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess

from io_measure import FIRMWARE, HERE, ROOT, bundle, flash, peer_link_command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="completed io_measure.py output directory")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    model = args.model.resolve()
    for path in (out, model):
        path.relative_to(ROOT / "build")
    out.mkdir(parents=True, exist_ok=False)
    obj = model / "obj"
    inputs = [FIRMWARE/"xip-workload.c", HERE/"xip_measure.py", HERE/"io_measure.py", FIRMWARE/"io-start.S", FIRMWARE/"io.ld",
              HERE/"bench/serial_peer.cpp", ROOT/"dv/soc/boot/nor.hpp", ROOT/"dv/soc/boot/image.py",
              model/"inputs.json", obj/"VFlightIoProbe__ALL.a"]
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    result = dict(commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  input_sha256={str(p.relative_to(ROOT)): sha(p) for p in inputs}, status="running")
    receipt = out / "result.json"
    commands = result["commands"] = []

    def run(name, command, negative=False):
        command = list(map(str, command))
        proc = subprocess.run(command, capture_output=True, text=True)
        (out/name).write_text(proc.stdout + proc.stderr)
        commands.append(dict(command=command, log=name, returncode=proc.returncode))
        receipt.write_text(json.dumps(result, indent=2)+"\n")
        if not negative:
            proc.check_returncode()
        return proc

    gcc = "riscv64-unknown-elf-gcc"
    elf, binary = out/"xip.elf", out/"xip.bin"
    run("link.log", [gcc, "-march=rv32imfc_zicsr", "-mabi=ilp32f", "-Os", "-ffreestanding",
        "-fno-builtin", "-fdata-sections", "-ffunction-sections", "-msmall-data-limit=0",
        "-Wall", "-Wextra", "-Werror", "-Ibuild/t20/map", "-Ibuild/t30/qspi", "-Ibuild/t20/i1/uart",
        "-nostdlib", "-Wl,--gc-sections", f"-Wl,-Map={out}/xip.map", "-T", FIRMWARE/"io.ld",
        FIRMWARE/"io-start.S", FIRMWARE/"xip-workload.c", "-lgcc", "-o", elf])
    run("disassembly", ["riscv64-unknown-elf-objdump", "-d", elf])
    listing = run("symbols", ["riscv64-unknown-elf-nm", "-n", elf]).stdout
    syms = {p[2]: int(p[0], 16) for line in listing.splitlines() if len(p := line.split()) == 3}
    run("binary.log", ["riscv64-unknown-elf-objcopy", "-O", "binary", elf, binary])
    payload = binary.read_bytes()
    payload += bytes(-len(payload) % 4)
    image = flash({1: bundle(payload, bytes.fromhex("73005010"), start_lite=False, allocation=syms["__app_used"])})
    body = struct.pack("<3I", 0x00150513, 0x00150513, 0x00008067)
    local_offset = syms["local_step"] - syms["_start"]
    assert payload[local_offset:local_offset+len(body)] == body
    image[0xe000:0xe000+len(body)] = body
    run("build-peer.log", peer_link_command(model, HERE/"bench/serial_peer.cpp", out/"peer"))
    for case in ("normal", "bad-flash-instruction"):
        if case != "normal":
            image[0xe006] ^= 0x10  # second ADDI increments by zero
        rom = out/(case+".flash")
        rom.write_bytes(image)
        wire = out/(case+".wire")
        proc = run(case+".log", [out/"peer", rom, format(syms["get_byte"], "x"), format(syms["f01_fault"], "x"),
                   wire, "6", "xip"], negative=case != "normal")
        if case != "normal":
            if proc.returncode != 1 or f"fault at {syms['f01_fault']:x} " not in proc.stderr:
                raise ValueError("corrupt instruction did not reach the firmware result check")
            result["negative_control"] = case
            continue
        magic, challenge, *times = struct.unpack("<8I", wire.read_bytes())
        if (magic, challenge) != (0x58313046, 0xbc438201):
            raise ValueError("wire identity mismatch")
        for kind, triple in (("word_load", times[:3]), ("three_instruction_call", times[3:])):
            local, idle, contended = triple
            if not 0 < local < idle < contended:
                raise ValueError(f"{kind} access order: {triple}")
            result[kind] = dict(sram_cycles=local, xip_idle_cycles=idle, xip_behind_cs1_cycles=contended)
    result["status"] = "pass"
    receipt.write_text(json.dumps(result, indent=2)+"\n")
    print(result["word_load"], result["three_instruction_call"], result["negative_control"])


if __name__ == "__main__":
    main()
