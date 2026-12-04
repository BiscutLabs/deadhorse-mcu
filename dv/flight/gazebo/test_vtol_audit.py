import unittest
from dataclasses import replace

from vtol_audit import Sample, STEP_NS, WEIGHT_N, rear_pin_sequence, recovered_handling, score, steering_checks


class TransitionOracleTest(unittest.TestCase):
    def setUp(self):
        hover = (1350,1350,1280,1000,2000,1500,1500,1500,1500)
        cruise = (1140,1140,1000,2000,1000,1608,1608,1200,1200)
        self.rows = []
        for i in range(7200):
            base = Sample(i*STEP_NS,4.,0.,0.,0.,0.,(0.,0.),0.,hover,True,False,True)
            if 1000<=i<3500:
                base=replace(base,request=True,speed=20.,forward=20.,horizontal_speed=20.,inclination=5.,tilt=(90.,90.),
                             wing=WEIGHT_N,pulses=cruise if i>=1200 else hover)
            elif 3500<=i<3800:
                base=replace(base,speed=20.,forward=20.,horizontal_speed=20.,inclination=5.,tilt=(90.,90.),
                             wing=WEIGHT_N,pulses=cruise if i<3600 else hover)
            elif i>=7000:
                base=replace(base,armed=False,live=False,pulses=(0,)*9)
            self.rows.append(base)

    def test_measured_lift_and_order(self):
        self.assertTrue(all(score(self.rows)[0].values()))

    def test_forward_motor_cutoff_before_support(self):
        self.rows[1050]=replace(self.rows[1050],wing=0.,pulses=self.rows[1300].pulses)
        self.assertFalse(score(self.rows)[0]["rear_stop_after_wing_support"])

    def test_single_rear_pulse_hinge_jam_and_low_lift(self):
        for change in (dict(pulses=(1140,1140,1001,2000,1000,1608,1608,1200,1200)),
                       dict(tilt=(90.,65.)),dict(wing=.70*WEIGHT_N)):
            with self.subTest(change=change):
                rows=self.rows[:]
                rows[2700]=replace(rows[2700],**change)
                self.assertFalse(score(rows)[0]["wing_borne_dwell"])

    def test_failed_recovery(self):
        self.rows[3530]=replace(self.rows[3530],wing=0.)
        self.rows[6800]=replace(self.rows[6800],horizontal_speed=2.)
        checks,_=score(self.rows)
        self.assertFalse(checks["rear_restored_before_hover"])
        self.assertFalse(checks["recovered_hover"])

    def test_recovery_time_rebound_and_sustained_hold(self):
        still=self.rows[4000]
        passing=[still]*4000
        self.assertTrue(all(recovered_handling(passing)[0].values()))
        self.assertFalse(recovered_handling([replace(still,horizontal_speed=2.)]*8600+passing)[0]["timely_recovery"])
        early=passing[:]
        early[750]=replace(still,horizontal_speed=1.12)
        self.assertFalse(recovered_handling(early)[0]["bounded_braking_rebound"])
        late=passing[:]
        late[1800]=replace(still,pitch_deg=4.,xy=(.5,0.))
        checks,_=recovered_handling(late)
        self.assertFalse(checks["recovered_position_hold"])
        self.assertFalse(checks["recovered_attitude_ringdown"])

    def test_missing_sample_or_time_skew(self):
        with self.assertRaises(ValueError):
            score(self.rows[:700]+self.rows[701:])

    def test_single_unapplied_physical_pulse(self):
        radio=[[992,992,1811,992,1811],[992,992,172,992,1811]]
        pins={i:(4000*i,(1140,1140,1200 if i<100 else 1000),511,511) for i in range(1000)}
        self.assertTrue(rear_pin_sequence(radio,[0,4_000_000],pins))
        pins[500]=(2_000_000,(1140,1140,1002),511,511)
        self.assertFalse(rear_pin_sequence(radio,[0,4_000_000],pins))

    def test_cruise_steering_and_release(self):
        fixed=self.rows[1400]
        heading=-178.
        samples=[]
        for count,control,sign in ((500,992,0),(2000,1647,1),(1500,992,0),(2000,336,-1),(2500,992,0)):
            for i in range(count):
                heading=(heading-sign*.006+180)%360-180
                samples.append(replace(fixed,stick_right=control,heading_deg=heading,
                                       track_deg=heading,bank_deg=sign*6.))
        self.assertTrue(all(steering_checks(samples)[0].values()))
        checks,_=steering_checks([replace(s,heading_deg=-s.heading_deg) for s in samples])
        self.assertFalse(checks["right_bank_and_turn"])
        checks,_=steering_checks([replace(s,track_deg=-178.) for s in samples])
        self.assertFalse(checks["left_bank_and_turn"])
        checks,_=steering_checks([replace(s,bank_deg=4.) if s.stick_right==992 else s for s in samples])
        self.assertFalse(checks["right_release_holds_heading"])
        self.assertFalse(steering_checks([replace(s,stick_right=992) for s in samples])[0]["cruise_steering_sequence"])


if __name__=="__main__":
    unittest.main()
