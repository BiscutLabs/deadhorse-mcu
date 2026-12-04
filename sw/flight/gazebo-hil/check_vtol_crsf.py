"""Compare optimized and bytewise UART receivers on all 26 frame boundary offsets."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

from check_altitude import ROOT, image_digests, rc_frame


def link_loss_frame():
    body=bytes([0x14,100,100,0,0,0,0,0,0,0,0])
    remainder=int.from_bytes(body+b"\0","big")
    while remainder.bit_length()>8:
        remainder ^= 0x1d5 << (remainder.bit_length()-9)
    return bytes([0xc8,len(body)+1])+body+bytes([remainder])


def check(firmware):
    chunks=[]
    expected=[]
    byte_count=bad=0
    def send(data):
        nonlocal byte_count
        if data:
            for i in range(0,len(data),96):
                chunk=data[i:i+96]; chunks.append(chunk); byte_count+=len(chunk)
        else: chunks.append(b"")

    def rc(armed,marker):
        return bytes.fromhex(rc_frame(armed,0,True,0,round(16*101325),marker,
                             [(0,992+marker%17),(11,1024),(12,1024),(13,1024),(14,1024),(15,marker%2047+1)]))

    def note(packet): expected.append((bad,packet[2:-1].hex()))
    def single(packet): note(packet); send(packet)
    for k in range(30): single(rc(False,k))
    single(rc(True,31))
    send(b"")
    first_on=len(chunks)-1
    for split in range(27):
        # Force the next good packet to wrap after exactly 'split' bytes.
        pad=(256-split-byte_count)%256
        if pad: send(b"\x55"*pad)
        frame=rc(True,40+split)
        note(frame)
        if split: send(frame[:split])
        if split<26: send(frame[split:])
        # Repeat that ring alignment with a whole frame available in one DMA
        # release so the native adapter takes both contiguous spans at once.
        pad=(256-split-byte_count)%256
        if pad: send(b"\x55"*pad)
        single(rc(True,240+split))
        # Process valid, corrupt, valid at one release. The incorrect CRC must
        # count once and cannot override the still-armed receiver.
        left,right=rc(True,90+split),rc(True,130+split)
        corrupt=bytearray(rc(False,170+split)); corrupt[-1]^=1
        note(left); bad+=1; note(right)
        send(left+corrupt+right)
        # Verify recovery from an invalid length byte.
        send(bytes([0xc8,1,0x55]))
    loss=link_loss_frame(); held=rc(True,211)
    note(loss); note(held); send(loss+held)
    send(b""); link_off=len(chunks)-1
    single(rc(False,212)); single(rc(True,213))
    send(b""); next_on=len(chunks)-1
    single(rc(False,214)); send(b""); final_off=len(chunks)-1
    text="".join("0 0 2048 0 0 0 "+(data.hex() or "-")+"\n" for data in chunks)
    outputs=[]
    for name in ("rt-bytewise","rt-sil"):
        result=subprocess.run([firmware/name],input=text,text=True,capture_output=True,
                              env={**os.environ,"DH_CRSF_TRACE":"1"},check=True)
        events=[l.split() for l in result.stderr.splitlines() if l.startswith("RC ")]
        if [(int(e[2]),e[3]) for e in events]!=expected:
            raise ValueError(f"{name} accepted corrupt data or lost/reordered an external frame")
        outputs.append((result.stdout,result.stderr))
    if outputs[0]!=outputs[1]:
        raise ValueError("bytewise and optimized peers disagree on callback epoch, content, errors or outputs")
    pulses=[list(map(int,l.split()[2:])) for l in outputs[0][0].splitlines()[1:]]
    if not all(pulses[first_on]) or any(pulses[link_off]) or not all(pulses[next_on]) or any(pulses[final_off]):
        raise ValueError("valid link-loss and explicit disarm/rearm controls failed")
    return dict(status="passed",wire_bytes=byte_count,receiver_callbacks=len(expected),bad_crc=bad,
                split_points=27,wire_sha256=hashlib.sha256(b"".join(chunks)).hexdigest(),
                bytewise_sha256=hashlib.sha256((firmware/"rt-bytewise").read_bytes()).hexdigest())


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    out=args.output.resolve(); out.relative_to(ROOT/"build"); out.mkdir(parents=True,exist_ok=False)
    receipt=image_digests(args.firmware)
    try:
        receipt.update(check(args.firmware.resolve()))
        print(json.dumps(receipt))
    except (ValueError,subprocess.SubprocessError) as error:
        receipt.update(status="failed",error=str(error))
        raise
    finally:
        (out/"result.json").write_text(json.dumps(receipt,indent=2)+"\n")
