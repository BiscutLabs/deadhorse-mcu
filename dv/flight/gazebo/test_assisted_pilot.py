"""Exercise physical controller reports and independently decode the assisted radio bytes."""
import unittest

from assisted_pilot import AssistedRadio
from realtime_audit import GNSS_EMPTY, rc_channels, receiver_gnss, wide_fix_format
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

    def test_y_requires_armed_rising_edges_and_clears_on_disarm_or_loss(self):
        self.radio = AssistedRadio(XboxPilot(reader=self.reader, assisted=True, vtol=True), vtol=True)
        sequence = [(0,172),(0x9000,172),(0x8000,172),(0,172),
                    (0x8000,1811),(0x8000,1811),(0,1811),(0x8000,172),
                    (0,172),(0x8000,1811),(0xa000,172)]
        for buttons, expected in sequence:
            channels = self.sample(buttons=buttons)
            self.assertEqual(channels[2], expected)
            self.assertEqual(channels[5], 1760)
        self.sample()
        self.sample(buttons=0x1000)
        self.sample()
        self.assertEqual(self.sample(buttons=0x8000)[2], 1811)
        self.reader.raw = None
        self.assertIsNone(self.radio.sample_pilot(0,sensors())[1])
        self.assertEqual(self.sample(buttons=0x8000)[2:5], [172,992,172])

    def test_wide_fix_encoding_and_hysteresis(self):
        radio = AssistedRadio(vtol=True)
        previous, wide = (None,GNSS_EMPTY,0), False
        for i,(x, vx, marker, pos, speed) in enumerate((
            (2., .5, 0x5a5,1074,1074), (3., 22., 0x5a6,1027,1904),
            (32.,3.,0x5a6,1056,1144), (-100.,-22.,0x5a6,924,144),
            (29.,3.,0x5a5,1749,1324), (1100.,0.,0x5a6,1024,1024))):
            state = sensors((i+1)*100_000_000,gnss_east_m=x,gnss_east_m_s=vx)
            _, cmd = radio.sample_pilot(0,state)
            c = rc_channels(cmd.frame())
            self.assertEqual((c[7],c[11],c[13]),(marker,pos,speed))
            self.assertEqual(c[15],0 if i==5 else i+1)
            wide = wide_fix_format(state,previous[0],wide)
            previous, expected = receiver_gnss(state,previous,dict(radio.diagnostics,
                                               gnss_word=list(radio.gnss_word)),wide)
            self.assertEqual(c[11:],expected)
            self.assertEqual(wide,c[7]==0x5a6)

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
