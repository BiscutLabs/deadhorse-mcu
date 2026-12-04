"""Exercise physical controller reports and independently decode the assisted radio bytes."""
import unittest

from assisted_pilot import AssistedRadio
from realtime_audit import rc_channels
from xbox_pilot import PROFILE, XINPUT, XboxPilot


def sensors(t=100000000, **values):
    state = dict(sim_ns=t, pressure_sim_ns=t, pressure_pa=101325., gnss_sim_ns=t,
                 gnss_east_m=2., gnss_north_m=-1., gnss_east_m_s=.50, gnss_north_m_s=-.30)
    state.update(values)
    return state


class Reader:
    profile = XINPUT
    raw = None
    def __call__(self):
        return self.raw


class AssistedPilotTest(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()
        self.radio = AssistedRadio(XboxPilot(reader=self.reader, assisted=True))

    def sample(self, *, buttons=0, lt=0, rt=0, lx=0, ly=0, rx=0, ry=0):
        self.reader.raw = (0, buttons, lt, rt, lx, ly, rx, ry)
        _, frame = self.radio.sample_pilot(0, sensors())
        return rc_channels(frame.frame()) if frame else None

    def test_axis_independence(self):
        self.sample()
        neutral = self.sample(buttons=0x1000)
        self.assertEqual(neutral[:7], [992, 992, 172, 992, 1811, 1811, 992])
        for raw, chan, expected in (({"rt":255},6,1811),({"lt":255},6,172),
                ({"lx":32767},0,1811),({"lx":-32768},0,172),({"ly":32767},1,1811),
                ({"ly":-32768},1,172),({"rx":32767},3,172),({"rx":-32768},3,1811)):
            with self.subTest(raw=raw):
                target = neutral.copy()
                target[chan] = expected
                self.assertEqual(self.sample(**raw), target)
                self.assertEqual(self.sample(), neutral)
        self.assertEqual(self.sample(ry=32767), neutral)
        self.assertEqual(self.sample(lt=200,rt=200), neutral)
        self.assertEqual(self.sample(lt=10,rt=0), neutral)
        self.assertEqual(self.sample(lx=1000,ly=-1000,rx=700), neutral)

    def test_arm_requires_both_triggers_released_and_a_new_press(self):
        for field in ("lt","rt"):
            self.sample()
            self.assertEqual(self.sample(buttons=0x1000, **{field:127})[4], 172)
            self.assertEqual(self.sample(buttons=0x1000)[4], 172)
            self.sample()
            self.assertEqual(self.sample(buttons=0x1000)[4], 1811)
            self.assertEqual(self.sample(buttons=0x3000)[4], 172)
        self.reader.profile = PROFILE
        self.assertIsNone(self.sample())
        self.reader.profile = XINPUT
        self.assertEqual(self.sample(buttons=0x1000)[4], 172)

    def test_navigation_freshness_range_and_wrap(self):
        def send(state):
            _, f = self.radio.sample_pilot(0,state)
            return rc_channels(f.frame())[11:]
        self.sample()
        self.assertEqual(send(sensors()), [1074,999,1074,994,1])
        self.assertEqual(send(sensors(t=300000000,gnss_sim_ns=150000000)), [1074,999,1074,994,1])
        self.assertEqual(send(sensors(t=400000000,gnss_east_m=50)), [1024,1024,1024,1024,0])
        self.assertEqual(send(sensors(t=500000000)), [1074,999,1074,994,2])
        self.radio.gnss_counter = 2047
        self.assertEqual(send(sensors(t=600000000)), [1074,999,1074,994,1])
