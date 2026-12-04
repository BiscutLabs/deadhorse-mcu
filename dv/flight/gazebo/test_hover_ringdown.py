import math
import unittest

from hover_ringdown import STEP_NS, compare_windows, evaluate


class RingdownChecks(unittest.TestCase):
    def frames(self, pitch=0., roll=0., climb=0., duration=4.5):
        channels = [992]*16
        channels[4:6] = [1811, 1811]
        for i in range(1+round(duration/.002)):
            t = i*.002
            ch = channels.copy()
            ch[1] = 1811 if i == 0 else 992
            wave = math.sin(math.tau*2*t) if t >= 3 else 0.
            a = math.radians(pitch*wave)/2
            b = math.radians(roll*wave)/2
            ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
            yield i*STEP_NS, t, 2+climb*wave, (ca*cb, ca*sb, sa*cb, -sa*sb), ch, True

    def test_undisturbed_pose_and_coverage(self):
        receipt = evaluate(self.frames())
        self.assertEqual(receipt["status"], "passed")
        self.assertAlmostEqual(receipt["windows"][0]["start_s"], 3.002)
        self.assertFalse(evaluate(self.frames(duration=3.9))["checks"]["eligible_neutral_after_movement"])

    def test_independent_tilt_and_height_negative_controls(self):
        for kwargs, key in ((dict(pitch=1.2), "pitch_pp_within_2deg"),
                            (dict(roll=1.2), "roll_pp_within_2deg"),
                            (dict(climb=.06), "height_pp_within_10cm")):
            with self.subTest(key=key):
                result = evaluate(self.frames(**kwargs))
                self.assertEqual([k for k, ok in result["checks"].items() if not ok], [key])

    def test_sensor_loss_and_missing_observations_rejected(self):
        trace = list(self.frames())
        trace[1601] = (*trace[1601][:-1], False)
        with self.assertRaisesRegex(ValueError, "lost sensor"):
            evaluate(trace)
        del trace[1601]
        with self.assertRaisesRegex(ValueError, "missing plant"):
            evaluate(trace)

    def test_replay_requires_original_neutral_intervals(self):
        result = evaluate(self.frames())
        reference = result["windows"]
        self.assertEqual(compare_windows(result, reference)["status"], "passed")
        for change in (dict(start_s=7.0, end_s=8.5), dict(end_s=5.8)):
            expected = dict(reference[0], **change)
            compared = compare_windows(result, [*reference, expected])
            self.assertFalse(compared["checks"]["all_reference_holds_observed"])
            self.assertEqual(compared["missing_reference_hold_starts_s"], [expected["start_s"]])

    def test_ineligible_controls_and_ground_cannot_qualify(self):
        for condition in ("commanded", "disarmed", "ground", "never moved"):
            trace = []
            for n, t, z, q, ch, h in self.frames():
                if condition == "ground":
                    z = .10
                elif condition == "disarmed":
                    ch[4] = 172
                elif condition == "commanded":
                    ch[0] = 1811
                elif condition == "never moved":
                    ch[1] = 992
                trace.append((n, t, z, q, ch, h))
            with self.subTest(condition=condition):
                self.assertFalse(evaluate(trace)["checks"]["eligible_neutral_after_movement"])


if __name__ == "__main__":
    unittest.main()
