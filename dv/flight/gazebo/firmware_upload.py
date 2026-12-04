"""Verify or reload the volatile 64 KiB boot flash of an already configured Nexys bench."""
import argparse
from collections import deque
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import time
import zlib

import stream_wire as wire
from stream_link import StreamLink, RAW_HEADER, observation


BUILD = Path(__file__).resolve().parents[3]/"build"
PROFILE = "gazebo-reloadable-bmi270-crsf-pwm9"
BLOCK_BYTES = 16
BLOCKS = 4096


def backing_image(image):
    physical = BLOCKS*BLOCK_BYTES
    if len(image)==physical:
        return image
    if not physical<len(image)<=0x1000000 or len(image)%4096:
        raise ValueError("expected a 65536-byte backing or a complete larger ABI3 flash with an erased tail")
    magic,version,stride,capacity,a,b,g,crc = struct.unpack_from("<8I",image)
    if (magic!=0x32425352 or version!=2 or capacity!=len(image) or crc!=zlib.crc32(image[:28]) or
            not stride or stride%4096 or (g,a,b)!=(4096,4096+stride,4096+2*stride) or b+stride>capacity):
        raise ValueError("larger flash must contain a valid directory for its entire logical capacity")
    if image.count(b"\xff",physical)!=len(image)-physical:
        raise ValueError("programmed data outside the 65536-byte backing cannot be uploaded")
    return image[:physical]


def inputs(release_path, flash_path, *, release_bytes=None, flash_bytes=None):
    release_path.resolve(strict=True).relative_to(BUILD)
    release = json.loads(release_path.read_bytes() if release_bytes is None else release_bytes)
    fixture_id = bytes.fromhex(release["fixture_id"])
    if (len(fixture_id)!=16 or release["profile"]!=PROFILE or release["schema"]!=1 or
            release["main_sram_bytes"]!=32768 or release["flash_bytes"]!=65536):
        raise ValueError("expected a qualified reloadable 32 KiB Gazebo bench release")
    return release,backing_image(flash_path.read_bytes() if flash_bytes is None else flash_bytes)


def exchange(link, command, seq, payload=b"", timeout=2.):
    link.send(wire.encode(command,link.session,seq,payload))
    deadline = time.monotonic()+timeout
    while (remain := deadline-time.monotonic()) > 0:
        reply = link.receive(remain)
        if reply is None:
            break
        if reply["session"]!=link.session:
            continue
        if reply["kind"]=="flash":
            if reply["seq"]!=seq or reply["command"]!=command:
                raise ValueError(f"loader reply for wrong command/block, expected {command:#x}/{seq}")
            if reply["status"]:
                raise ValueError(f"loader rejected command {command:#x} block {seq}, status {reply['status']}")
            return reply
        if reply["kind"]=="status" and command==wire.START and reply["seq"]==seq:
            if reply["rate"]!=500 or reply["capabilities"]!=7 or reply["flags"]:
                raise ValueError("fixture did not accept an idle streaming session")
            return reply
    raise TimeoutError(f"no loader reply for command {command:#x}, block {seq}")


def transaction(link, fixture_id, image, *, force=False, verify_only=False,force_stop=False):
    if len(image)!=BLOCK_BYTES*BLOCKS or len(fixture_id)!=16 or (verify_only and (force or force_stop)):
        raise ValueError("loader needs a 64 KiB flash, 16-byte fixture ID and a single upload policy")
    checksum = zlib.crc32(image)
    sha = hashlib.sha256(image).hexdigest()
    exchange(link,wire.START,0x52535421 if force_stop else 1)
    ident = exchange(link,wire.FLASH_IDENT,2)
    if bytes.fromhex(ident["data"])!=fixture_id:
        raise ValueError("runtime fixture design ID differs from its local qualification")
    initial = exchange(link,wire.FLASH_INFO,3)
    complete = initial["next_block"]==BLOCKS and initial["checksum"]==checksum
    if verify_only and (not complete or initial["holding_reset"]):
        raise ValueError("running flash is incomplete, held in reset, or has a different checksum")
    # START cancels any unfinished installation, including one interrupted
    # after its last WRITE but before BOOT. BEGIN reestablishes ownership.
    changed = force or not complete or initial["holding_reset"]
    bytes_read = 0

    def write_image():
        begun = exchange(link,wire.FLASH_BEGIN,4)
        if not begun["holding_reset"] or begun["next_block"] or begun["checksum"]:
            raise ValueError("BEGIN did not hold the MCU and clear the write count and CRC")
        prefix = 0
        for i in range(BLOCKS):
            block = image[i*BLOCK_BYTES:(i+1)*BLOCK_BYTES]
            prefix = zlib.crc32(block,prefix)
            ack = exchange(link,wire.FLASH_WRITE,i,block)
            if not ack["holding_reset"] or ack["next_block"]!=i+1 or ack["checksum"]!=prefix:
                raise ValueError(f"WRITE {i} did not acknowledge its exact prefix while holding reset")

    def readback(held):
        nonlocal bytes_read
        digest = hashlib.sha256()
        for i in range(BLOCKS):
            ack = exchange(link,wire.FLASH_READ,i)
            if (ack["next_block"]!=BLOCKS or ack["checksum"]!=checksum or
                    ack["holding_reset"]!=held):
                raise ValueError(f"READ {i}: image state changed during readback")
            digest.update(bytes.fromhex(ack["data"]))
            bytes_read += BLOCK_BYTES
        return digest.hexdigest()

    if not changed:
        observed = readback(initial["holding_reset"])
        if observed!=sha:
            if verify_only:
                raise ValueError("live flash SHA-256 differs despite matching CRC")
            changed = True
    if changed:
        write_image()
        observed = readback(True)
        if observed!=sha:
            raise ValueError("uploaded flash failed independent SHA-256 readback; MCU held in reset")
    if not verify_only:
        boot = exchange(link,wire.FLASH_BOOT,5,struct.pack("<I",checksum))
        if boot["holding_reset"] or boot["next_block"]!=BLOCKS or boot["checksum"]!=checksum:
            raise ValueError("cold boot did not release MCU with the complete verified image")
    final = exchange(link,wire.FLASH_INFO,6)
    if final["holding_reset"] or final["checksum"]!=checksum or final["next_block"]!=BLOCKS:
        raise ValueError("post-verification image identity or reset state changed")
    return dict(session=link.session,fixture_id=fixture_id.hex(),flash_sha256=observed,
                flash_crc32=f"{checksum:08x}",bytes_read=bytes_read,
                bytes_written=BLOCKS*BLOCK_BYTES if changed else 0,cold_boot=not verify_only,
                force_stop=force_stop)


def prepare(port, folder, release_path, flash_path, *, force=False,verify_only=False,force_stop=False,
            required_profile=None):
    release_bytes = release_path.read_bytes()
    source_image = flash_path.read_bytes()
    source_sha = hashlib.sha256(source_image).hexdigest()
    if required_profile is not None:
        metadata = json.loads(flash_path.with_name("expected.json").read_bytes())
        if metadata.get("profile") != required_profile or metadata.get("sha256") != source_sha:
            raise ValueError(f"expected {required_profile} build metadata matching the firmware image")
    release,image = inputs(release_path,flash_path,release_bytes=release_bytes,flash_bytes=source_image)
    path = folder/"loader.wire"
    with path.open("xb") as raw:
        with StreamLink(port,raw,acquire_session=True) as link:
            proof = transaction(link,bytes.fromhex(release["fixture_id"]),image,
                                force=force,verify_only=verify_only,force_stop=force_stop)
            proof["transport"] = getattr(link.port,"settings",{"port":port,"baud":wire.BAUD})
    with path.open("rb") as raw:
        proof["wire_sha256"] = hashlib.file_digest(raw,"sha256").hexdigest()
    with path.open("rb") as raw:
        replay = ReplayWire(raw,proof["session"])
        repeated = transaction(replay,bytes.fromhex(release["fixture_id"]),image,
                               force=force,verify_only=verify_only,force_stop=force_stop)
        if any(proof[k]!=v for k,v in repeated.items()):
            raise ValueError("recorded loader wire differs from the observed transaction")
        replay.finish()
        proof["preamble_bytes"] = replay.decoder.preamble_bytes
    proof.update(qualification_sha256=hashlib.sha256(release_bytes).hexdigest(),
                 source_flash_sha256=source_sha,
                 source_flash_bytes=len(source_image),backing_flash_bytes=len(image),
                 fixture_profile=release["profile"],wire_replayed=True)
    if required_profile is not None:
        proof["firmware_profile"] = required_profile
    (folder/"loader.json").write_text(json.dumps(proof,indent=2)+"\n")
    return proof


class ReplayWire:
    """Replay serial chunks in their recorded order and byte-check all outbound requests."""
    def __init__(self, stream, session):
        self.session = session
        self.stream = stream
        self.pending = deque()
        self.decoder = wire.StreamDecoder(session)
        self.stamp = 0
        self.started = False

    def record(self):
        header = self.stream.read(RAW_HEADER.size)
        if not header:
            return None,None
        direction,stamp,count = RAW_HEADER.unpack(header)
        body = self.stream.read(count)
        if stamp<self.stamp or not count or len(body)!=count or direction not in (b"R",b"W"):
            raise ValueError("invalid raw loader wire record")
        self.stamp = stamp
        return direction,body

    def received(self, data):
        for packet in self.decoder.feed(data):
            if packet["session"]==self.session:
                self.pending.append(observation(packet))

    def send(self, packet):
        while True:
            direction,body = self.record()
            if direction==b"R":
                self.received(body)
                continue
            if direction!=b"W" or body!=packet:
                raise ValueError("loader wire differs from required request")
            if (self.pending and not self.started) or any(r["kind"]=="flash" for r in self.pending):
                raise ValueError("unrequested loader reply predates request")
            self.started = True
            return

    def receive(self, timeout):
        while not self.pending:
            direction,body = self.record()
            if direction!=b"R":
                raise ValueError("loader wire lacks a reply before the next request")
            self.received(body)
        return self.pending.popleft()

    def finish(self):
        while True:
            direction,body = self.record()
            if direction is None: break
            if direction!=b"R":
                raise ValueError("unexpected trailing loader command")
            self.received(body)
        if self.decoder.buffer or any(r["kind"]=="flash" for r in self.pending):
            raise ValueError("incomplete or trailing loader reply")

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bench-release",required=True,type=Path)
    p.add_argument("--firmware",required=True,type=Path,
                   help="64 KiB backing or complete ABI3 flash with an erased tail above 64 KiB")
    p.add_argument("--output",type=Path,help="fresh receipt directory, default build/firmware-uploads/<unique>")
    p.add_argument("--port",default="COM3")
    policy = p.add_mutually_exclusive_group()
    policy.add_argument("--always-write",action="store_true")
    policy.add_argument("--verify-only",action="store_true")
    p.add_argument("--force-stop",action="store_true",help="explicitly take over an active bench session")
    args = p.parse_args()
    if args.verify_only and args.force_stop:
        p.error("--verify-only cannot take over an active session")
    if args.output:
        folder = args.output.resolve()
        folder.relative_to(BUILD)
        folder.mkdir(parents=True,exist_ok=False)
    else:
        parent = BUILD/"firmware-uploads"
        parent.mkdir(parents=True,exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="upload-",dir=parent))
    proof = prepare(args.port,folder,args.bench_release,args.firmware,
                    force=args.always_write,verify_only=args.verify_only,force_stop=args.force_stop)
    print(json.dumps(dict(proof,receipt=str(folder/"loader.json")),indent=2))


if __name__=="__main__":
    main()
