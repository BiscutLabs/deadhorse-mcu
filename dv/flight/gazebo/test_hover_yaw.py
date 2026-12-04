import math
import unittest

from check_hover_yaw import score
from receiver import AssistedDemand


class HoverYawChecks(unittest.TestCase):
    def trace(self, *, rebound=False, flat=False):
        heading=179.
        tick=0
        samples=[]
        for direction in (-1,1):
            for length in (3., .38):
                for stick,span in ((direction,length),(0,2.1)):
                    n=round(span/.002)
                    for k in range(n):
                        rate=0. if flat else (45.*direction if stick else
                              -15.*direction if rebound and 50<=k<160 else 0.)
                        heading += rate*.002
                        q=math.radians(heading)*.5
                        ch=AssistedDemand(armed=True,yaw_left=stick).channels()
                        samples.append((tick*2_000_000,tick*.002,2.,(math.cos(q),0.,0.,math.sin(q)),ch,True))
                        tick+=1
        return samples

    def test_sign_wrap_and_motion(self):
        result=score(self.trace(),mirrored=True)
        self.assertEqual(result["status"],"passed")
        self.assertEqual(len(result["events"]),4)
        self.assertTrue(all(r["command_travel_deg"]>0 for r in result["events"]))

    def test_headings_that_reverse_or_do_not_respond(self):
        self.assertFalse(score(self.trace(rebound=True),mirrored=True)["checks"]["stops_without_counter_rotation"])
        self.assertFalse(score(self.trace(flat=True),mirrored=True)["checks"]["commanded_rotation"])

    def test_incomplete_maneuvers_and_missing_samples(self):
        self.assertFalse(score(self.trace()[:2000],mirrored=True)["checks"]["representative_commands"])
        trace=self.trace()
        del trace[1700]
        with self.assertRaisesRegex(ValueError,"missing physical pose"):
            score(trace,mirrored=True)


if __name__=="__main__":
    unittest.main()
