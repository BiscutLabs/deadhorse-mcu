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

    def test_bumper_yaw_acro_channel_and_camera_orbit(self):
        import math
        from realtime import CameraOrbit
        from xbox_audit import XboxReports

        self.radio = AssistedRadio(
            XboxPilot(reader=self.reader, assisted=True, vtol=True, bumper_yaw=True, acro=True),
            vtol=True,
        )
        self.sample()
        neutral = self.sample(buttons=0x1000)
        self.assertEqual(neutral[4], 1811)
        self.assertEqual(neutral[5], 1680)
        self.assertEqual(neutral[3], 992)
        # LB yaws left (+1 -> 1811), RB yaws right (-1 -> 172), both cancel, right stick does not yaw.
        self.assertEqual(self.sample(buttons=0x0100)[3], 1811)
        self.assertEqual(self.sample(buttons=0x0200)[3], 172)
        self.assertEqual(self.sample(buttons=0x0300)[3], 992)
        self.assertEqual(self.sample(rx=32767, ry=-32768)[3], 992)

        # Independent XboxReports audit agrees on bumper_yaw + acro channel.
        oracle = XboxReports("xbox-vtol", button_events=True, bumper_yaw=True, acro=True)
        ident = dict(slot=0, vid=0x045e, pid=0x02e0, axes=5, buttons=16, type=1, subtype=1,
                     winmm_slot=0, xinput_slot=0,
                     raw_path=r"\\?\HID#{00001124-0000-1000-8000-00805F9B34FB}&VID_045E&PID_02E0&IG_00#test")
        self.reader.identity = ident
        self.radio = AssistedRadio(
            XboxPilot(reader=self.reader, assisted=True, vtol=True, bumper_yaw=True, acro=True),
            vtol=True,
        )
        for seq, buttons in enumerate((0, 0x1000, 0x0100, 0x0200), 1):
            self.sample(buttons=buttons)
            r = dict(self.radio.last_reading, identity=ident,
                     host_ns=1_000_000_000 + seq*20_000_000, read_ns=1_000_000_000 + seq*20_000_000,
                     poll_seq=seq, poll_started_ns=1_000_000_000 + seq*20_000_000 - 200_000,
                     poll_finished_ns=1_000_000_000 + seq*20_000_000 - 100_000,
                     poll_age_ns=200_000, max_age_ns=40_000_000, expired=False, interlock_cut=None)
            oracle.poll(dict(reading=r, host_ns=r["host_ns"]-1, poll_end_ns=r["host_ns"],
                             flight_s=0, next_radio_seq=seq))
            oracle.pending = None
            oracle.frames += 1

        # CameraOrbit rotates azimuth/elevation on right stick and snaps behind heading on R3.
        orbit = CameraOrbit((-2.7, -1.25, 0.41))
        az0, el0 = orbit.azimuth, orbit.elevation
        state = {"quaternion_wxyz": [1.0, 0.0, 0.0, 0.0]}
        self.assertIsNone(orbit.update({"valid": True, "profile": XINPUT, "raw": [1, 0, 0, 0, 0, 0, 0, 0]}, state, 0.02))
        moved = orbit.update({"valid": True, "profile": XINPUT, "raw": [2, 0, 0, 0, 0, 0, 32767, 32767]}, state, 0.05)
        self.assertIsNotNone(moved)
        self.assertLess(orbit.azimuth, az0)
        self.assertLess(orbit.elevation, el0)
        snapped = orbit.update({"valid": True, "profile": XINPUT, "raw": [3, 0x0080, 0, 0, 0, 0, 0, 0]}, state, 0.02)
        self.assertIsNotNone(snapped)
        self.assertAlmostEqual(snapped[0], -orbit.radius * math.cos(math.radians(10.)), places=4)
        self.assertAlmostEqual(snapped[1], 0.0, places=4)
        self.assertEqual(orbit.reset(), (-2.7, -1.25, 0.41))

    def test_xbox_menu_sim_reset_disarms_pulses_ch5_and_audits(self):
        from realtime import SimReset
        from xbox_audit import XboxReports

        self.radio = AssistedRadio(
            XboxPilot(reader=self.reader, assisted=True, vtol=True, bumper_yaw=True, acro=True),
            vtol=True,
        )
        # Arm and latch Y forward request.
        self.sample()
        self.assertEqual(self.sample(buttons=0x1000)[4], 1811)
        self.sample()
        self.assertEqual(self.sample(buttons=0x8000)[2], 1811)
        # Pressing Menu (0x0010) immediately disarms, clears Y, and pulses CH5=300 for 10 ticks.
        ch = self.sample(buttons=0x0010)
        self.assertEqual((ch[2], ch[4], ch[5]), (172, 172, 300))
        # Remaining 9 ticks keep CH5=300 and block re-arming with A.
        for _ in range(9):
            ch = self.sample(buttons=0x1000)
            self.assertEqual((ch[4], ch[5]), (172, 300))
        # After reset window expires, CH5 returns to 1680 and A can arm cleanly again.
        ch = self.sample()
        self.assertEqual((ch[4], ch[5]), (172, 1680))
        self.assertEqual(self.sample(buttons=0x1000)[4], 1811)

        # Independent XboxReports audit agrees across Menu press + brief interlock_cut Menu tap.
        oracle = XboxReports("xbox-vtol", button_events=True, bumper_yaw=True, acro=True)
        ident = dict(slot=0, vid=0x045e, pid=0x02e0, axes=5, buttons=16, type=1, subtype=1,
                     winmm_slot=0, xinput_slot=0,
                     raw_path=r"\\?\HID#{00001124-0000-1000-8000-00805F9B34FB}&VID_045E&PID_02E0&IG_00#test")
        self.reader.identity = ident
        self.radio = AssistedRadio(
            XboxPilot(reader=self.reader, assisted=True, vtol=True, bumper_yaw=True, acro=True),
            vtol=True,
        )
        sim_reset = SimReset(cooldown_s=0.5)
        triggers = []
        cut = None
        for seq, (t_s, buttons) in enumerate(
            ((0.0, 0), (0.02, 0x1000), (0.04, 0x0010), (0.06, 0x0010), (0.08, 0)), 1
        ):
            self.sample(buttons=buttons)
            t_ns = 1_000_000_000 + seq * 20_000_000
            if buttons & 0x0010:
                cut = dict(seq=seq, raw=list(self.reader.raw), identity=ident,
                           started_ns=t_ns - 200_000, finished_ns=t_ns - 100_000,
                           previous_started_ns=t_ns - 20_200_000,
                           profile=XINPUT, previous_profile=XINPUT, previous_identity=ident)
            r = dict(self.radio.last_reading, identity=ident,
                     host_ns=t_ns, read_ns=t_ns, poll_seq=seq,
                     poll_started_ns=t_ns - 200_000, poll_finished_ns=t_ns - 100_000,
                     poll_age_ns=200_000, max_age_ns=40_000_000, expired=False, interlock_cut=cut)
            oracle.poll(dict(reading=r, host_ns=t_ns - 1, poll_end_ns=t_ns,
                             flight_s=0, next_radio_seq=seq))
            oracle.pending = None
            oracle.frames += 1
            triggers.append(sim_reset.triggered(r, t_s))
        self.assertEqual(triggers, [False, False, True, False, False])
        # A brief Menu tap captured only in interlock_cut after cooldown also triggers once.
        cut2 = dict(seq=99, raw=[99, 0x0010, 0, 0, 0, 0, 0, 0], profile=XINPUT)
        r_tap = dict(valid=True, profile=XINPUT, raw=[100, 0, 0, 0, 0, 0, 0, 0], interlock_cut=cut2)
        self.assertTrue(sim_reset.triggered(r_tap, 1.0))
        self.assertFalse(sim_reset.triggered(r_tap, 1.02))

    def test_extended_gnss_range_0x5a7_encoding_hysteresis_and_audit(self):
        radio = AssistedRadio(vtol=True, extended_range=True)
        previous, scale = (None, GNSS_EMPTY, 0), 0
        for i, (x, vx, marker, pos, speed) in enumerate((
            (2., .5, 0x5a5, 1074, 1074),
            (120., 12., 0x5a6, 1144, 1504),
            (950., 28., 0x5a7, 1262, 1584),
            (-2800., -32., 0x5a7, 324, 384),
            (850., 18., 0x5a7, 1236, 1384),
            (700., 15., 0x5a6, 1724, 1624),
            (4100., 0., 0x5a7, 1024, 1024),
        )):
            state = sensors((i + 1) * 100_000_000, gnss_east_m=x, gnss_east_m_s=vx)
            _, cmd = radio.sample_pilot(0, state)
            c = rc_channels(cmd.frame())
            self.assertEqual((c[7], c[11], c[13]), (marker, pos, speed))
            self.assertEqual(c[15], 0 if i == 6 else i + 1)
            scale = wide_fix_format(state, previous[0], scale, extended=True)
            previous, expected = receiver_gnss(state, previous, dict(radio.diagnostics,
                                               gnss_word=list(radio.gnss_word)), scale)
            self.assertEqual(c[11:], expected)
            self.assertEqual(scale, {0x5a5: 0, 0x5a6: 1, 0x5a7: 2}[c[7]])
