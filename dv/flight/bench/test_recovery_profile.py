"""Verify the host recovery utility at both public staging addresses using a wire peer."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from board_recovery import check
from wire_protocol import crc, decode, request


class RecoveryPeer:
    def __init__(self, base):
        self.base = base
        self.memory = bytearray(range(256))
        self.denied = []

    def __enter__(self): return self
    def __exit__(self, *_): pass
    def reset_input_buffer(self): pass
    def flush(self): pass

    def write(self, wire):
        frame = decode(wire[:-1])
        _, op, seq, address, length = struct.unpack_from("<BBHIH", frame)
        payload = frame[10:-4]
        assert length == len(payload) and int.from_bytes(frame[-4:], "little") == crc(frame[:-4])
        offset = address - self.base
        if op == 5:
            reply = bytes.fromhex("00014448303517010000")
        elif not 0 <= offset <= 252:
            self.denied.append(address)
            reply = b"\x02"
        elif op == 1:
            reply = b"\0" + self.memory[offset:offset+4]
        elif op == 2:
            for lane in range(4):
                if payload[4] & (1 << lane):
                    self.memory[offset+lane] = payload[lane]
            reply = b"\0"
        elif op == 3:
            self.memory[offset:offset+length] = payload
            reply = b"\0" + length.to_bytes(2, "little")
        else:
            raise ValueError(op)
        self.response = request(op | 128, seq, address, reply)

    def read_until(self, *_):
        return self.response


class RecoveryProfileTest(unittest.TestCase):
    def test_both_windows_and_restore(self):
        for kib, base in ((16, 0x20003980), (32, 0x20007980)):
            peer = RecoveryPeer(base)
            serial = SimpleNamespace(Serial=lambda *_args, **_kwargs: peer)
            with self.subTest(kib=kib), patch.dict(sys.modules, serial=serial):
                receipt = check("stub") if kib == 16 else check("stub", kib)
                self.assertEqual(receipt["staging_address"], base)
                self.assertEqual(peer.memory, bytes(range(256)))
                self.assertEqual(peer.denied, ([0x20003980] if kib == 32 else []) + [base+256])

    def test_wrong_profile_fails_before_writing(self):
        peer = RecoveryPeer(0x20003980)
        serial = SimpleNamespace(Serial=lambda *_args, **_kwargs: peer)
        with patch.dict(sys.modules, serial=serial), self.assertRaisesRegex(ValueError, "old recovery"):
            check("stub", 32)
        self.assertEqual(peer.memory, bytes(range(256)))
