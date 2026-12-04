from dataclasses import replace
import unittest

from airplane_audit import score
from vtol_audit import Sample, STEP_NS, WEIGHT_N


class AirplaneOracleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        hover=(1350,1350,1280,1000,2000,1500,1500,1500,1500)
        fixed=(1155,1155,1000,2000,1000,1608,1608,1268,1268)
        base=Sample(0,6.,0.,0.,0.,0.,(0.,0.),0.,hover,True,False,True)
        cls.samples=[]
        cls.bounds={}
        def add(point):
            cls.samples.append(replace(point,stamp=len(cls.samples)*STEP_NS))
        for _ in range(500):
            add(base)
        z,course=6.,178.
        for label,n,x,y in (("convert",8500,992,992),("right",1500,1647,992),("center1",1000,992,992),
                            ("left",1500,336,992),("center2",1000,992,992),("pull",1000,992,582),
                            ("high",2000,992,992),("push",750,992,1402),("low",2000,992,992)):
            start=len(cls.samples)
            for i in range(n):
                bank=15. if x>1000 else -15. if x<900 else 0.
                climb=1.2 if y<900 else -1.2 if y>1000 else 0.
                z+=climb*.002
                course=(course-bank*.00065+180)%360-180
                add(replace(base,z=z,speed=22.,horizontal_speed=22.,forward=22.,vertical_speed=climb,
                            request=True,tilt=(90.,90.),wing=1.12*WEIGHT_N,
                            pulses=hover if label=="convert" and i<500 else fixed,
                            stick_right=x,stick_forward=y,heading_deg=course,track_deg=course,
                            bank_deg=bank,pitch_deg=-2.-3*climb))
            cls.bounds[label]=(start,len(cls.samples))
        for i in range(3500):
            add(replace(base,z=z,speed=22. if i<40 else 0.,horizontal_speed=22. if i<40 else 0.,
                        forward=22. if i<40 else 0.,tilt=(90.,90.) if i<40 else base.tilt,
                        wing=WEIGHT_N if i<40 else 0.,pulses=fixed if i<30 else hover))
        add(replace(base,armed=False,live=False))

    def changed(self,groups,mutate):
        samples=self.samples[:]
        for group in groups:
            start,end=self.bounds[group]
            for i in range(start,end):
                samples[i]=mutate(samples[i])
        return score(samples)[0]

    def test_all_commands_and_changed_trim(self):
        checks,metrics=score(self.samples)
        self.assertTrue(all(checks.values()), checks)
        self.assertGreater(metrics["return_height_m"],metrics["entry_height_m"]+.5)

    def test_pitch_sign_and_real_climb(self):
        checks=self.changed(("pull","push"),lambda s:replace(s,pitch_deg=-4.-s.pitch_deg))
        self.assertFalse(checks["pull_signed_pitch"])
        self.assertFalse(checks["push_signed_pitch"])
        checks=self.changed(("pull",),lambda s:replace(s,vertical_speed=0.))
        self.assertFalse(checks["pull_translated_in_height"])

    def test_old_altitude_and_unsettled_release(self):
        checks=self.changed(("high",),lambda s:replace(s,z=6.))
        self.assertFalse(checks["pull_retains_new_height"])
        checks=self.changed(("low",),lambda s:replace(s,vertical_speed=-1.))
        self.assertFalse(checks["push_releases_to_trim"])

    def test_demands_bank_sense_and_turn_on_ground(self):
        checks=self.changed(("left",),lambda s:replace(s,bank_deg=7.))
        self.assertFalse(checks["left_bank_and_turn"])
        checks=self.changed(("right",),lambda s:replace(s,track_deg=178.))
        self.assertFalse(checks["right_bank_and_turn"])
        checks=self.changed(("center1",),lambda s:replace(s,bank_deg=5.))
        self.assertFalse(checks["right_release"])
        checks=self.changed(("pull","push"),lambda s:replace(s,stick_forward=992))
        self.assertFalse(checks["pilot_sequence"])
        checks=self.changed(("pull",),lambda s:replace(s,stick_climb=1400))
        self.assertFalse(checks["pilot_channels"])

    def test_wing_and_rear_pin_loss_during_maneuver(self):
        checks=self.changed(("pull",),lambda s:replace(s,wing=.5*WEIGHT_N))
        self.assertFalse(checks["wing_flight"])
        checks=self.changed(("center1",),lambda s:replace(s,pulses=(*s.pulses[:2],1004,*s.pulses[3:])))
        self.assertFalse(checks["wing_flight"])


if __name__=="__main__":
    unittest.main()
