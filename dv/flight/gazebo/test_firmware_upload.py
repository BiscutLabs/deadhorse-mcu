"""Loader host checks using an independent byte-level bench peer. No board is opened."""
import binascii
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from firmware_upload import BUILD, PROFILE, backing_image, inputs, prepare, transaction, ReplayWire
from realtime_audit import check_loader_evidence
from stream_link import observation, RAW_HEADER
from stream_wire import StreamDecoder


class FlashFixture:
    def __init__(self):
        self.session = 57920
        self.fixture_id = bytes.fromhex("d0502124677fd84b064c08c6ea2cc23e")
        self.flash = bytearray([0xff]*65536)
        self.held = True
        self.count = self.checksum = self.boots = self.writes = self.reads = 0
        self.deny = self.bad_read = self.bad_prefix = self.wrong_session = self.bad_id = False
        self.reply = None
        self.active = False
        self.accepting = False
        self.transcript = io.BytesIO()
        self.record(b"R",b"\x00\xccprevious/D")

    def record(self,direction,data):
        self.transcript.write(RAW_HEADER.pack(direction,self.transcript.tell(),len(data))+data)

    def send(self, data):
        assert self.reply is None
        marker,cmd,length,session,n = struct.unpack_from("<2sBBHI",data)
        assert marker==b"D2" and session==self.session and len(data)==length+12
        assert struct.unpack_from("<H",data,len(data)-2)[0]==binascii.crc_hqx(data[2:-2],65535)
        request = data[10:-2]
        self.record(b"W",data)
        t,payload = 0x85,b""
        status = 0
        if cmd==1:
            if self.active and n!=0x52535421:
                return
            self.active = False
            self.accepting = False
            t = 0x81
            payload = struct.pack("<IHHHH8I",10,7,500,0,0,*([0]*8))
        elif cmd==0x15:
            payload = bytes(16) if self.bad_id else self.fixture_id
        elif cmd==0x11:
            if self.deny: status = 1
            else:
                self.held = True
                self.accepting = True
                self.count = self.checksum = 0
        elif cmd==0x12:
            assert self.held and self.accepting and n==self.count
            self.flash[16*n:16*n+16] = request
            self.checksum = zlib.crc32(request,self.checksum)
            self.count += 1
            self.writes += 1
        elif cmd==0x13:
            self.reads += 1
            payload = bytes(self.flash[16*n:16*n+16])
            if self.bad_read and n==248:
                payload = bytes([payload[0]^4])+payload[1:]
        elif cmd==0x14:
            assert self.count==4096 and (self.accepting or not self.held) and int.from_bytes(request,"little")==self.checksum
            self.held = False
            self.boots += 1
        else:
            assert cmd==0x10
        if t==0x85:
            value = self.checksum ^ (int(self.bad_prefix and cmd==0x12 and n==19))
            payload = struct.pack("<BBBBII",cmd,status,self.held,0,self.count,value)+payload
        body = struct.pack("<BBHI",t,len(payload),session-1 if self.wrong_session else session,n)+payload
        frame = b"D2"+body+struct.pack("<H",binascii.crc_hqx(body,65535))
        self.record(b"R",frame[:9])
        self.record(b"R",frame[9:])
        decoder = StreamDecoder()
        assert not decoder.feed(frame[:9])
        packet, = decoder.feed(frame[9:])
        self.reply = observation(packet)

    def receive(self,timeout):
        reply,self.reply = self.reply,None
        return reply


class LoaderTest(unittest.TestCase):
    image = bytes((i*73+(i>>8))%256 for i in range(65536))

    def setUp(self):
        self.hw = FlashFixture()

    def apply(self, **opts):
        return transaction(self.hw,self.hw.fixture_id,self.image,**opts)

    def test_general_application_is_identified_by_bytes(self):
        BUILD.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            folder = Path(tmp)
            flash, release = folder/"unrelated-app.flash",folder/"gazebo-hil.json"
            flash.write_bytes(self.image)
            config = dict(schema=1,profile=PROFILE,fixture_id=self.hw.fixture_id.hex(),
                          flash_bytes=65536,main_sram_bytes=32768)
            release.write_text(json.dumps(config))
            self.assertEqual(inputs(release,flash),(config,self.image))
            (folder/"expected.json").write_text('{"profile":"unrelated"}')
            self.assertEqual(inputs(release,flash),(config,self.image))
            flash.write_bytes(self.image[:-1])
            with self.assertRaisesRegex(ValueError,"65536"):
                inputs(release,flash)

    def test_altitude_session_rejects_wrong_application_before_opening_device(self):
        BUILD.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp, patch("firmware_upload.StreamLink") as port:
            folder = Path(tmp)
            release, flash = folder/"release.json", folder/"slot-a.flash"
            release.write_text("{}")
            flash.write_bytes(self.image)
            profile = "gazebo-realtime-altitude500"
            for name, sha in (("manual", hashlib.sha256(self.image).hexdigest()), (profile, "0"*64)):
                (folder/"expected.json").write_text(json.dumps(dict(profile=name,sha256=sha)))
                with self.assertRaisesRegex(ValueError,"build metadata"):
                    prepare("test",folder,release,flash,required_profile=profile)
            port.assert_not_called()

    def test_larger_flash_requires_complete_geometry_and_erased_tail(self):
        logical = bytearray(b"\xff"*131072)
        struct.pack_into("<7I",logical,0,0x32425352,2,32768,131072,36864,69632,4096)
        struct.pack_into("<I",logical,28,zlib.crc32(logical[:28]))
        logical[65535]=0x32
        self.assertEqual(backing_image(logical),logical[:65536])
        for index in (65536,100000,131071):
            logical[index]=0x7f
            with self.assertRaisesRegex(ValueError,"programmed data"):
                backing_image(logical)
            logical[index]=0xff
        for index in (0,4,8,12,16,20,24,28):
            logical[index]^=1
            with self.assertRaisesRegex(ValueError,"directory"):
                backing_image(logical)
            logical[index]^=1
        logical[16]^=8
        struct.pack_into("<I",logical,28,zlib.crc32(logical[:28]))
        with self.assertRaisesRegex(ValueError,"directory"):
            backing_image(logical)

    def test_full_logical_file_receipt_ties_to_physical_readback(self):
        logical = bytearray(b"\xff"*131072)
        struct.pack_into("<7I",logical,0,0x32425352,2,32768,131072,36864,69632,4096)
        struct.pack_into("<I",logical,28,zlib.crc32(logical[:28]))
        logical[8192]=0x35
        @contextmanager
        def open_peer(port,raw,acquire_session):
            self.assertTrue(acquire_session)
            self.hw.port,self.hw.transcript = port,raw
            yield self.hw
        BUILD.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp, patch("firmware_upload.StreamLink",open_peer):
            folder = Path(tmp)
            check_loader_evidence(folder,{"session":13})  # archived fixed-image flight
            flash, release = folder/"logical.flash",folder/"release.json"
            flash.write_bytes(logical)
            release.write_text(json.dumps(dict(schema=1,profile=PROFILE,fixture_id=self.hw.fixture_id.hex(),
                                               flash_bytes=65536,main_sram_bytes=32768)))
            proof = prepare("peer",folder,release,flash)
            self.assertEqual((proof["source_flash_bytes"],proof["backing_flash_bytes"]),(131072,65536))
            self.assertEqual(proof["source_flash_sha256"],hashlib.sha256(logical).hexdigest())
            self.assertEqual(proof["flash_sha256"],hashlib.sha256(logical[:65536]).hexdigest())
            self.assertTrue(proof["wire_replayed"])
            self.assertEqual(self.hw.flash,logical[:65536])
            meta = dict(loader=proof,session=proof["session"]%65535+1)
            check_loader_evidence(folder,meta)
            with self.assertRaisesRegex(ValueError,"unbound"):
                check_loader_evidence(folder,{"session":13})
            with self.assertRaisesRegex(ValueError,"verified cold boot"):
                check_loader_evidence(folder,dict(meta,session=proof["session"]))
            with self.assertRaisesRegex(ValueError,"receipt differs"):
                check_loader_evidence(folder,dict(meta,loader=dict(proof,flash_sha256="0"*64)))
            with (folder/"loader.wire").open("ab") as modified:
                modified.write(b"additional bytes")
            with self.assertRaisesRegex(ValueError,"wire checksum"):
                check_loader_evidence(folder,meta)

    def test_cold_boot_swap_verify_and_reboot(self):
        first = self.apply()
        self.assertEqual((first["bytes_written"],self.hw.reads,self.hw.boots),(65536,4096,1))
        self.assertEqual(self.hw.flash,self.image)
        self.assertEqual(self.apply(verify_only=True)["bytes_written"],0)
        self.assertEqual((self.hw.reads,self.hw.boots),(8192,1))
        self.assertEqual(self.apply()["bytes_written"],0)
        self.assertEqual((self.hw.writes,self.hw.reads,self.hw.boots),(4096,12288,2))
        other = bytearray(self.image)
        other[271] ^= 32
        second = transaction(self.hw,self.hw.fixture_id,other)
        self.assertNotEqual(first["flash_sha256"],second["flash_sha256"])
        self.assertEqual((self.hw.flash,self.hw.boots),(other,3))

    def test_programmed_crc_with_bad_readback_never_releases(self):
        self.hw.bad_read = True
        with self.assertRaisesRegex(ValueError,"SHA-256"):
            self.apply()
        self.assertTrue(self.hw.held)
        self.assertEqual(self.hw.boots,0)
        self.hw.bad_read = False
        self.assertEqual(self.apply()["bytes_written"],65536)

    def test_restart_after_bad_prefix(self):
        self.hw.bad_prefix = True
        with self.assertRaisesRegex(ValueError,"WRITE 19"):
            self.apply()
        self.assertTrue(self.hw.held)
        self.assertEqual(self.hw.count,20)
        self.hw.bad_prefix = False
        self.assertEqual(self.apply()["bytes_written"],65536)

    def test_readback_failure_repairs_and_counts_both_passes(self):
        self.apply()
        self.hw.flash[800]^=1
        with self.assertRaisesRegex(ValueError,"SHA-256"):
            self.apply(verify_only=True)
        restored = self.apply()
        self.assertEqual((restored["bytes_read"],restored["bytes_written"]),(131072,65536))
        self.assertEqual(self.hw.flash,self.image)

    def test_refusals_and_stale_responses(self):
        with self.assertRaisesRegex(ValueError,"incomplete"):
            self.apply(verify_only=True)
        self.hw.bad_id = True
        with self.assertRaisesRegex(ValueError,"fixture design ID"):
            self.apply()
        self.hw.bad_id,self.hw.deny = False,True
        with self.assertRaisesRegex(ValueError,"rejected"):
            self.apply()
        self.hw.wrong_session = True
        with self.assertRaises(TimeoutError):
            self.apply()
        self.assertEqual((self.hw.writes,self.hw.boots),(0,0))

    def test_explicit_active_takeover(self):
        self.hw.active = True
        with self.assertRaises(TimeoutError):
            self.apply()
        self.assertTrue(self.hw.active)
        with self.assertRaises(ValueError):
            self.apply(verify_only=True,force_stop=True)
        self.assertTrue(self.apply(force_stop=True)["force_stop"])
        self.assertFalse(self.hw.active)

    def test_raw_wire_replay_and_corruption(self):
        expected = self.apply()
        stream = self.hw.transcript
        stream.seek(0)
        replay = ReplayWire(stream,self.hw.session)
        self.assertEqual(transaction(replay,self.hw.fixture_id,self.image),expected)
        replay.finish()
        self.assertEqual(replay.decoder.preamble_bytes,len(b"\x00\xccprevious/D"))
        damaged = bytearray(stream.getvalue())
        damaged[-3] ^= 4
        with self.assertRaisesRegex(ValueError,"CRC"):
            transaction(ReplayWire(io.BytesIO(damaged),self.hw.session),self.hw.fixture_id,self.image)


if __name__=="__main__":
    unittest.main()
