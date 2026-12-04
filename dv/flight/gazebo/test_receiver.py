"""Host receiver and capture-oracle regressions. No hardware is opened."""
import struct
import unittest

from receiver import channel_frame, Pilot, scripted_pilot
from realtime_audit import rc_channels
from stream_link import observation
import stream_wire as wire


class ReceiverTest(unittest.TestCase):
    def test_center_reference(self):
        expected = bytes.fromhex("c81816e0031ff8c0073ef0810f7ce0031ff8c0073ef0810f7cad")
        self.assertEqual(channel_frame([992] * 16), expected)
        self.assertEqual(rc_channels(expected), [992] * 16)

    def test_channels_and_faults(self):
        for i in range(16):
            channels = [992] * 16
            channels[i] = 2047
            frame = channel_frame(channels)
            self.assertEqual(rc_channels(frame), channels)
            damaged = bytearray(frame)
            damaged[3 + i] ^= 1
            with self.assertRaisesRegex(ValueError, "CRC"):
                rc_channels(bytes(damaged))

    def test_arm_and_loss(self):
        self.assertEqual(Pilot().channels()[:5], (992, 992, 172, 992, 172))
        self.assertEqual(scripted_pilot(1.2)[1].channels()[:5], (992, 992, 172, 992, 1811))
        self.assertIsNone(scripted_pilot(7.3)[1])
        self.assertTrue(scripted_pilot(8.3)[1].armed)
        self.assertFalse(scripted_pilot(9.3)[1].armed)

    def test_fragmented_pin_capture(self):
        # Encode a pin sample without the live serial adapter.
        axes = (-32768, 208, 1800, 511, -992, 32767)
        raw = struct.pack("<IH6hB", 0xffffffd1, 96, *axes, 6)
        packet = wire.encode(wire.SPI_READ, 2271, 47, raw)
        decoder = wire.StreamDecoder()
        self.assertEqual(decoder.feed(packet[:9]), [])
        self.assertEqual(decoder.feed(packet[9:-1]), [])
        row, = decoder.feed(packet[-1:])
        self.assertEqual(observation(row)["axes"], axes)
        with self.assertRaisesRegex(ValueError, "CRC"):
            wire.StreamDecoder().feed(packet[:-1] + bytes([packet[-1] ^ 8]))


if __name__ == "__main__":
    unittest.main()
