"""Exercise native and synthetic Xbox evidence without touching the controller or board."""
import argparse
from io import BytesIO, StringIO
import hashlib
import json
from pathlib import Path
import sys
import unittest

from realtime_audit import audit
from receiver import Pilot
from stream_link import RAW_HEADER
import stream_wire as wire
from xbox_audit import WINMM, XINPUT, XboxOutputs, XboxReports, disarm, valid_raw
from xbox_pilot import XboxPilot, XboxReplay

IDENT = dict(slot=0,vid=0x045e,pid=0x02e0,axes=6,buttons=10)
ZERO = list(Pilot().channels())
GROUND = [32768,32768,0,0,32768,32768,0,65535]


class FakeReader:
    identity = IDENT


def poll(verifier, reading, seq):
    verifier.poll(dict(reading=reading,host_ns=reading["host_ns"]-1,poll_end_ns=reading["host_ns"],flight_s=reading["flight_s"],
                       next_radio_seq=seq if reading["valid"] else None))
    if reading["valid"]:
        verifier.sent(seq,reading["channels"],reading["phase"],reading["host_ns"]+1)
        return seq+1
    return seq


def timed(reading, seq, previous=None):
    """Add synthetic worker timestamps to a device report for a software-only test."""
    row=reading.copy()
    stamp=row["host_ns"]
    start,end=stamp-200_000,stamp-100_000
    raw=row["raw"]
    profile=row["profile"]
    cut=previous["interlock_cut"] if previous else None
    prior=previous["poll_started_ns"] if previous else None
    if (not valid_raw(raw,profile) or disarm(raw,profile) or
            (previous and (previous["profile"]!=profile or previous["identity"]!=row["identity"]
                           or end-prior>=40_000_000))):
        cut=dict(seq=seq,raw=raw,identity=row["identity"],profile=profile,
                 previous_profile=previous["profile"] if previous else None,
                 previous_identity=previous["identity"] if previous else None,
                 started_ns=start,finished_ns=end,previous_started_ns=prior)
    row.update(poll_seq=seq,poll_started_ns=start,poll_finished_ns=end,read_ns=stamp,
               poll_age_ns=stamp-start,max_age_ns=40_000_000,expired=False,interlock_cut=cut)
    return row


class XboxAuditTest(unittest.TestCase):
    def test_all_reports_and_reconnect(self):
        peer, oracle = XboxReplay(), XboxReports("xbox-replay")
        seq=1
        for i in range(500):
            peer(i/50)
            seq=poll(oracle,peer.last_reading,seq)
        oracle.sent(seq,ZERO,"shutdown",oracle.last_poll+1)
        oracle.finish()

    def test_live_identity_and_loss(self):
        peer = XboxPilot(reader=FakeReader())
        peer.consume(0.,GROUND)
        good=timed(peer.last_reading,1)
        for row in (dict(good,identity=None),dict(good,source="xbox-replay"),
                    dict(good,raw=None,valid=True),dict(good,channels=[1811]*16)):
            with self.subTest(row=row), self.assertRaises(ValueError):
                poll(XboxReports("xbox"),row,1)
        oracle = XboxReports("xbox")
        peer.consume(.02,None)
        poll(oracle,timed(peer.last_reading,1),1)
        with self.assertRaisesRegex(ValueError,"without a valid"):
            oracle.sent(1,ZERO,"disarmed",oracle.last_poll+1)

    def test_snapshot_age_and_change(self):
        peer=XboxPilot(reader=FakeReader())
        peer.consume(0,GROUND)
        seed=dict(peer.last_reading,host_ns=1_000_000_000)
        first=timed(seed,1)
        oracle=XboxReports("xbox")
        seq=poll(oracle,first,1)
        repeated=dict(first,read_ns=1_001_000_000,host_ns=1_001_000_000,poll_age_ns=1_200_000)
        poll(oracle,repeated,seq)
        for mutation in (dict(poll_age_ns=1),dict(raw=[0]*8),dict(expired=True),
                         dict(poll_started_ns=1_900_000_000)):
            o=XboxReports("xbox")
            poll(o,first,1)
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                poll(o,{**repeated,**mutation},2)
        expired=dict(first,host_ns=1_045_000_000,read_ns=1_045_000_000,poll_age_ns=45_200_000,
                     expired=True,valid=False,channels=None,phase="controller-lost")
        poll(oracle,expired,3)
        with self.assertRaisesRegex(ValueError,"without a valid"):
            oracle.sent(3,ZERO,"disarmed",1_045_100_000)

    def test_cut_between_radio_ticks(self):
        peer=XboxPilot(reader=FakeReader())
        oracle=XboxReports("xbox")
        seq=1; prior=None
        for i,a in enumerate((0,1)):
            raw=GROUND.copy();raw[6]=a
            peer.consume(.02*i,raw)
            prior=timed(dict(peer.last_reading,host_ns=1_000_000_000+i*20_000_000),i+1,prior)
            seq=poll(oracle,prior,seq)
        self.assertTrue(oracle.armed)
        held=prior.copy()
        b=GROUND.copy(); b[6]=2
        cut=timed(dict(prior,raw=b,host_ns=1_025_000_000),3,prior)
        latest=timed(dict(held,channels=ZERO,phase="disarmed",host_ns=1_040_000_000),4,cut)
        poll(oracle,latest,seq)
        self.assertFalse(oracle.armed)
        with self.assertRaisesRegex(ValueError,"lacks"):
            falsecut={**latest["interlock_cut"],"raw":GROUND}
            poll(oracle,dict(latest,interlock_cut=falsecut,host_ns=1_041_000_000,
                             read_ns=1_041_000_000,poll_age_ns=1_200_000),seq+1)

    def test_xinput_switch_and_buttons(self):
        ident=dict(IDENT,axes=5,buttons=16,type=1,subtype=1,winmm_slot=0,xinput_slot=0,
                   raw_path=r"\\?\HID#{00001124-0000-1000-8000-00805F9B34FB}&VID_045E&PID_02E0&IG_00#8&test")
        o=XboxReports("xbox")
        prev=None
        for i,(buttons,armed) in enumerate(((0,False),(0x100,False),(0x1000,True),(0x2000,False))):
            c=ZERO.copy();c[4]=1811 if armed else 172
            r=dict(raw=[i,buttons,0,0,0,0,0,0],valid=True,channels=c,profile=XINPUT,
                   host_ns=1_000_000_000+i*20_000_000,flight_s=i*.02,source="xbox-input",
                   phase="armed" if armed else "disarmed",identity=ident)
            prev=timed(r,i+1,prev)
            poll(o,prev,i+1)
        r=dict(r,raw=GROUND,profile=WINMM,channels=ZERO,identity=IDENT,phase="disarmed",
               host_ns=1_080_000_000,flight_s=.08)
        updated=timed(r,5,prev)
        with self.assertRaisesRegex(ValueError,"switch interlock"):
            poll(o,dict(updated,interlock_cut=prev["interlock_cut"]),5)

    def test_output_interlocks(self):
        # Cross the native 32-bit time wrap. Zeroes establish disable on pins.
        base=0xfffff000
        def run(commands,pins):
            check=XboxOutputs(base)
            for t, throttle, arm in commands:
                ch=ZERO.copy(); ch[2],ch[4]=throttle,arm
                check.receiver((base+t)&0xffffffff,ch)
            for t,mask in pins: check.pins((base+t)&0xffffffff,mask)
            return check.finish()
        neutral=(0,172,172)
        arm=(20000,172,1811)
        thrust=(40000,992,1811)
        disarm=(60000,172,172)
        cmds=(neutral,arm,thrust,disarm)
        self.assertEqual(run(cmds,[(0,0),(21000,511),(61000,511),(66000,0)])
                         ["observed_arm_intervals"],1)
        run((neutral,arm,thrust,(220000,172,172)),[(0,0),(25000,511),(159000,0),(221000,0)])
        for commands,pins in (
            ((neutral,disarm),[(0,0),(30000,1),(64000,0)]),  # only one stray OE bit
            (cmds,[(0,0),(20010,511),(64000,0)]),           # start bit, before arm packet completes
            (cmds,[(0,0),(30000,511),(66621,0)]),           # >6ms after B reaches MCU
            (cmds,[(0,0),(30000,511),(61500,0),(63000,511),(65000,0)]),
            ((neutral,arm,thrust,(220000,172,172)),[(21000,511),(160001,0),(221000,0)]),
            ((neutral,arm,thrust,(210000,992,1811),(250000,172,172)),
             [(25000,511),(150000,0),(220000,511),(251000,0)]),
        ):
            with self.subTest(pins=pins), self.assertRaises(ValueError): run(commands,pins)


def physical_reports(path):
    peer = XboxPilot(reader=FakeReader())
    oracle = XboxReports("xbox")
    seq=1
    prior=None
    for i,line in enumerate(path.read_text().splitlines(),1):
        t, status, raw=json.loads(line)
        peer.consume(t,raw if status==0 else None)
        # The original capture stores changed reports, not individual worker
        # poll times. Only the report contents are physical in this replay.
        prior=timed(dict(peer.last_reading,host_ns=1_000_000_000+i*5_000_000),i,prior)
        seq=poll(oracle,prior,seq)
    oracle.sent(seq,ZERO,"shutdown",oracle.last_poll+1)
    oracle.finish()
    return dict(valid_reports=oracle.frames,raw_report_sha256=hashlib.sha256(path.read_bytes()).hexdigest())

def background_reports(path):
    oracle=XboxReports("xbox")
    seq=1
    polls=0
    profiles=set()
    for line in path.read_text().splitlines():
        reading=json.loads(line)
        seq=poll(oracle,reading,seq)
        polls+=1
        if reading["valid"]: profiles.add(reading["profile"])
    oracle.sent(seq,ZERO,"shutdown",oracle.last_poll+1)
    oracle.finish()
    return dict(polls=polls,valid_frames=oracle.frames,profiles=sorted(profiles),
                background_capture_sha256=hashlib.sha256(path.read_bytes()).hexdigest())


class MemoryFiles:
    def __init__(self, content): self.content=content
    def __truediv__(self,key): return MemoryFiles(self.content[key])
    def open(self,mode="r"):
        return BytesIO(self.content) if "b" in mode else StringIO(self.content.decode())


def rewrite_wire(raw, mutate):
    # Retain the serial read chunk boundaries while recomputing frame CRCs.
    stream=BytesIO(raw)
    records=[]
    by_direction={b"R":bytearray(),b"W":bytearray()}
    while head:=stream.read(RAW_HEADER.size):
        direction,_,size=RAW_HEADER.unpack(head)
        by_direction[direction].extend(stream.read(size))
        records.append((head,direction,size))
    updated={}
    for direction,body in by_direction.items():
        out=bytearray()
        for p in wire.StreamDecoder().feed(body):
            out.extend(wire.encode(p["kind"],p["session"],p["seq"],mutate(p)))
        assert len(out)==len(body)
        updated[direction]=BytesIO(out)
    return b"".join(head+updated[d].read(size) for head,d,size in records)


def neutral_wire(raw):
    def neutral(p):
        data=p["payload"]
        if p["kind"] in (wire.PILOT,wire.RC_READ):
            return (data[:4] if p["kind"]==wire.RC_READ else b"")+Pilot().frame()
        return data
    return rewrite_wire(raw,neutral)


def fixture_faults(folder):
    original=json.loads((folder/"result.json").read_bytes())
    raw=(folder/"uart.wire").read_bytes()
    for fault in ("concealed-stop-fault","duplicate-spi-start","lost-release"):
        meta=dict(original)
        events=[]
        for line in (folder/"events.jsonl").open():
            row=json.loads(line)
            if row["kind"]=="status" and row["seq"]==3:
                if fault=="concealed-stop-fault": row.update(missed=99,flags=16)
                if fault=="lost-release":
                    row["ticks"]+=1
                    meta["final"]=row
            if row["kind"]=="spi" and fault=="duplicate-spi-start": row["start_us"]=0
            events.append(json.dumps(row,separators=(",",":"))+"\n")
        def mutate(p):
            data=p["payload"]
            if p["kind"]==wire.STATUS_REPLY and p["seq"]==3:
                fields=list(wire.STATUS_BODY.unpack(data))
                if fault=="concealed-stop-fault": fields[4],fields[8]=16,99
                if fault=="lost-release": fields[5]+=1
                return wire.STATUS_BODY.pack(*fields)
            if p["kind"]==wire.SPI_READ and fault=="duplicate-spi-start":
                return bytes(4)+data[4:]
            return data
        files={"events.jsonl":"".join(events).encode(),"uart.wire":rewrite_wire(raw,mutate)}
        meta.update({k+"_sha256":hashlib.sha256(v).hexdigest() for k,v in files.items()})
        if fault=="lost-release":
            assert not audit(MemoryFiles(files),meta)["checks"]["fixture_counters"]
        else:
            try: audit(MemoryFiles(files),meta)
            except ValueError as exc:
                expected="summary differs" if fault=="concealed-stop-fault" else "SPI transactions overlap"
                if expected not in str(exc): raise
            else: raise AssertionError(f"fault accepted: {fault}")
        print(f"PASS {fault} rejected")

def negative_captures(folder):
    original=json.loads((folder/"result.json").read_bytes())
    assert original["source"]=="xbox-replay" and all(audit(folder,original)["checks"].values())
    raw=(folder/"uart.wire").read_bytes()
    for scenario,expected in (("reports-lost","raw controller validity"),
                              ("all-disarmed","physical OE outside eligible")):
        meta={**original,"source":"xbox"}
        events=[]
        prior=None
        poll_seq=0
        for line in (folder/"events.jsonl").open():
            r=json.loads(line)
            if r["kind"]=="gamepad":
                report=r["reading"]
                report.update(source="xbox-input",identity=IDENT)
                if scenario=="reports-lost": report["raw"]=None
                elif report["valid"]: report.update(raw=GROUND,phase="disarmed",channels=ZERO)
                else: report.update(raw=None,phase="controller-lost",channels=None)
                poll_seq+=1
                prior=timed(report,poll_seq,prior)
                r.update(reading=prior,poll_end_ns=prior["host_ns"])
            if scenario=="all-disarmed":
                if r["kind"]=="pilot":
                    r.update(channels=ZERO,frame=Pilot().frame().hex(),
                             phase="shutdown" if r["phase"]=="shutdown" else "disarmed")
                if r["kind"]=="rc": r["frame"]=Pilot().frame().hex()
            events.append(json.dumps(r,separators=(",",":"))+"\n")
        files={"events.jsonl":"".join(events).encode(),
               "uart.wire":neutral_wire(raw) if scenario=="all-disarmed" else raw}
        meta.update({k+"_sha256":hashlib.sha256(v).hexdigest() for k,v in files.items()})
        try: audit(MemoryFiles(files),meta)
        except ValueError as exc:
            if expected not in str(exc): raise
            print(f"PASS {scenario} rejected: {exc}")
        else: raise AssertionError(f"fault accepted: {scenario}")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--physical-reports",type=Path)
    p.add_argument("--background-reports",type=Path,help="recorded physical BackgroundXbox JSONL")
    p.add_argument("--replay",type=Path,help="passing Xbox replay capture directory")
    opt=p.parse_args()
    if not unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(XboxAuditTest)).wasSuccessful():
        sys.exit(1)
    if opt.physical_reports: print(json.dumps(physical_reports(opt.physical_reports)))
    if opt.background_reports: print(json.dumps(background_reports(opt.background_reports)))
    if opt.replay:
        negative_captures(opt.replay)
        fixture_faults(opt.replay)
