"""Verify the receiver extension from physical controller reports to CRSF wire bytes."""
import unittest

from altitude_pilot import AltitudeRadio
from realtime_audit import controller_pressure, rc_channels
from xbox_pilot import PROFILE, XINPUT, XboxPilot


class Pad:
    def __call__(self):
        return self.report


class AltitudePilotTests(unittest.TestCase):
    def test_controller(self):
        for profile in (XINPUT, PROFILE):
            with self.subTest(profile=profile):
                pad = Pad()
                pad.profile = profile
                radio = AltitudeRadio(XboxPilot(reader=pad))
                def read(button=0, y=0, lost=False):
                    if profile == XINPUT:
                        raw = (0, button << 12, 0, 0, 0, y, 0, 0)
                    else:
                        raw = (32768, 32767-y, 32768, 0, 32768, 32768, button, 65535)
                    pad.report = None if lost else raw
                    _, result = radio.sample_pilot(1., dict(sim_ns=20000000, pressure_sim_ns=20000000, pressure_pa=101325.))
                    return rc_channels(result.frame()) if result else None
                self.assertEqual(read()[4:7], [172,172,992])
                self.assertEqual(read(1)[4:7], [1811,172,992])
                self.assertEqual(read(4,32767)[5:7], [1811,1811])
                self.assertEqual(read(4,-32767)[5:7], [1811,172])
                self.assertEqual(read()[5:7], [1811,992])
                self.assertEqual(read(4)[5], 172)
                self.assertIsNone(read(lost=True))
                self.assertEqual(read(4)[4:7], [172,172,992])

    def test_pressure(self):
        radio = AltitudeRadio()
        radio.engaged_at = 2.
        def frame(t, stamp, pa):
            phase, p = radio.sample_pilot(t, dict(sim_ns=stamp or 0, pressure_sim_ns=stamp, pressure_pa=pa))
            return phase, rc_channels(p.frame())
        _, cold = frame(0., None, None)
        self.assertEqual(cold[7:11], [992,0,0,0])
        _, original = frame(1., 20000000, 101325.)
        self.assertEqual(original[7], 0x5a5)
        self.assertEqual(original[8]+2048*original[9], 1621200)
        self.assertEqual(original[10], 1)
        hold, same = frame(3., 20000000, 101325.)
        self.assertEqual((hold, same[2], same[5], same[7:11]), ("hold",172,1811,original[7:11]))
        loss, frozen = frame(58.4, 40000000, 101320.)
        self.assertEqual((loss, frozen[7:11]), ("pressure-loss", original[7:11]))
        restored, changed = frame(59.2, 60000000, 101320.)
        self.assertEqual((restored, changed[10]), ("pressure-return", 2))
        radio.sample = 2047
        _, wrapped = frame(59.3, 80000000, 101320.)
        self.assertEqual(wrapped[10], 0)

    def test_delayed_source_cannot_refresh_pressure(self):
        radio = AltitudeRadio()
        previous = (None, 0, 0)
        for stamp, age, pa, accepted, word, seq in (
                (20_000_000, 1_000_000_000, 101320., None, 0, 0),
                (1_040_000_000, 39_999_999, 101300., 1_040_000_000, 1620800, 1),
                (1_060_000_000, 40_000_000, 101280., 1_040_000_000, 1620800, 1),
                (1_080_000_000, 1_000_000_000, 101290., 1_040_000_000, 1620800, 1),
                (1_100_000_000, 1_000_000_000, 101310., 1_040_000_000, 1620800, 1),
                (2_120_000_000, 0, 101350., 2_120_000_000, 1621600, 2)):
            state = dict(sim_ns=stamp+age, pressure_sim_ns=stamp, pressure_pa=pa)
            _, frame = radio.sample_pilot(0., state)
            marker = 992 if accepted is None else 0x5a5
            expected = [marker, word%2048, word//2048, seq]
            self.assertEqual(rc_channels(frame.frame())[7:11], expected)
            if age >= 40_000_000:
                forged = dict(pressure_sim_ns=stamp, pressure_raw=round(pa*16))
                with self.assertRaisesRegex(ValueError, "eligible native sample"):
                    controller_pressure(state, previous, forged)
            previous, channels = controller_pressure(state, previous, radio.diagnostics)
            self.assertEqual(channels, expected)


if __name__ == "__main__":
    unittest.main()
