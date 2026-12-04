"""Known wire records at both control cadences, including exact deadline failures."""
import struct
import hashlib
import tempfile
import unittest
import zlib
from pathlib import Path

from board_run import inspect_wire
from stream_run import BUILD, inspect_stream


class BoardReceiptTest(unittest.TestCase):
    def receipt(self, profile, reads, frame, transfer):
        nonce, digest = 19, 37
        records = b"".join(bytes((epoch + 3*i) % 256 for i in range(64)) for epoch in range(reads))
        words = [0x42313046, nonce, reads, 2*reads, digest, frame,
                 *([transfer]*reads), *([frame]*6), 8000000]
        body = struct.pack("<"+"I"*len(words), *words)
        wire = records + body + struct.pack("<I", zlib.crc32(body))
        expected = {"profile":profile, "digest":digest, "sha256":"test"}
        return wire, expected, nonce

    def test_control_and_io_have_independent_deadlines(self):
        for profile, reads, budget in (("fixed",6,8000), ("float",12,16000)):
            for frame, transfer, control_ok, spi_ok in (
                    (budget-1,1199,True,True), (budget,1199,False,True), (budget-1,1200,True,False)):
                with self.subTest(profile=profile, frame=frame, transfer=transfer):
                    result = inspect_wire(*self.receipt(profile, reads, frame, transfer))
                    self.assertEqual(result["control_meets_deadline"], control_ok)
                    self.assertEqual(result["spi_upper_bound_meets_deadline"], spi_ok)

    def test_reject_damaged_data_or_receipt(self):
        wire, expected, nonce = self.receipt("float", 12, 14000, 1100)
        for at in (0, 768, len(wire)-1):
            with self.subTest(at=at), self.assertRaises(ValueError):
                damaged = bytearray(wire)
                damaged[at] ^= 1
                inspect_wire(damaged, expected, nonce)


class StreamReceiptTest(unittest.TestCase):
    def inspect(self, sequence_fault=False, crc_fault=False, lost_tick=False, wrong_control=False, late=False,
                unified=None):
        def checked(body):
            return body + struct.pack("<I", zlib.crc32(body))
        payload = bytes(range(0, 144, 3))
        records = bytearray()
        for n in range(6):
            sequence = n - int(sequence_fault and n == 3)
            ticks = (0xffffe000 + (n + int(lost_tick and n >= 3))*8000) & 0xffffffff
            publication = n
            if n == 3 and late:
                publication = n-1
            if n == 3 and wrong_control:
                publication = n-2
            records.extend(checked(payload + struct.pack("<III", sequence, ticks, publication)))
        if crc_fault:
            records[59] ^= 1
        trailer = [0x53313046, 13, 6, 12, 99, 6000, 1100, 4000, 8000000]
        if unified is not None:
            boundary = bytearray.fromhex("26 48 93 ad f2 13 5d 70 d1 67 42 fe 8b 30 95 1c")
            if unified == "boundary":
                boundary[8] ^= 1
            records = boundary + records
            trailer[0] = 0x55313046
            trailer.extend((13 ^ 0x20004008 ^ 0x3a5, 13 ^ 0x95ac3143, 0x5f76, 0x20004180))
            field = {"instruction":9, "guard":10, "queue":12}.get(unified)
            if field is not None:
                trailer[field] ^= 1
        records.extend(checked(struct.pack("<"+"I"*len(trailer), *trailer)))
        with tempfile.TemporaryDirectory(dir=BUILD) as temp:
            wire = Path(temp)/"test.wire"
            wire.write_bytes(records)
            native = struct.pack("<6I", 1, 2, 3, 4, 5, 99)
            expected = {"profile":"fixed", "stream_frames":6, "digest":99,
                        "native_trace_sha256":hashlib.sha256(native).hexdigest()}
            if unified is not None:
                expected.update(sram_layout="unified", recorder_queue_address=0x20004180)
            return inspect_stream(wire, expected, 13, native)

    def test_counter_wrap_and_faults(self):
        result = self.inspect()
        self.assertEqual((result["counter_wraps"], result["bytes_per_second"]), (1, 64000))
        self.assertEqual(self.inspect(late=True)["records_matching_older_publication"], 1)
        for fault in ("sequence_fault", "crc_fault", "lost_tick", "wrong_control"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.inspect(**{fault:True})

    def test_check_boundary_and_crc_valid_upper_receipts(self):
        result = self.inspect(unified="valid")
        self.assertEqual(result["boundary_tx_bytes"], 16)
        self.assertEqual(result["recorder_queue_address"], 0x20004180)
        for field in ("boundary", "instruction", "guard", "queue"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.inspect(unified=field)


if __name__ == "__main__":
    unittest.main()
