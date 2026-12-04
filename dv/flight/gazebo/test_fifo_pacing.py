"""Host-only clock-discipline regression with independent virtual oscillators."""
import unittest

from realtime import FifoPacing


def run_clocks(drift_ppm, disciplined, target, stall_ticks, reverse=False):
    # The physical clock consumes exactly one FIFO entry per tick. An independent
    # source oscillator produces samples. A scheduled host pause
    # delivers the entire backlog together, preserving every source sample.
    controller = FifoPacing(target)
    queued, upstream = target, 0
    phase = 0
    correction = 0
    low = high = queued
    for tick in range(300_000):
        drift = -drift_ppm if reverse and tick>=150_000 else drift_ppm
        period = (1_000_000-drift)*(1_000_000-correction)
        phase += 1_000_000**2
        produced, phase = divmod(phase,period)
        upstream += produced
        if not 40_000 <= tick%85_000 < 40_000+stall_ticks:
            queued += upstream
            upstream = 0
        high=max(high,queued)
        queued-=1
        low=min(low,queued)
        if disciplined and tick%250==249:
            correction=controller.observe(queued)
    return low,high


class FifoPacingTest(unittest.TestCase):
    def test_both_drift_signs_and_reversal(self):
        for target,stall in ((10,7),(14,10)):
            for drift in (-275,275):
                for reverse in (False,True):
                    with self.subTest(target=target,drift=drift,reverse=reverse):
                        low,high=run_clocks(drift,True,target,stall,reverse)
                        self.assertGreaterEqual(low,0)
                        self.assertLessEqual(high,16)
                low,high=run_clocks(drift,False,target,stall)
                self.assertTrue(low<0 or high>16)

    def test_median_slew_saturation_recovery(self):
        c=FifoPacing(14)
        self.assertEqual([c.observe(v) for v in (14,14,0,14,14)],[0]*5)
        ramp=[c.observe(0) for _ in range(16)]
        self.assertEqual(ramp[-1],2000)
        self.assertTrue(all(0<=b-a<=250 for a,b in zip(ramp,ramp[1:])))
        self.assertEqual([c.observe(14) for _ in range(16)][-1],100)
        self.assertEqual([c.observe(16) for _ in range(16)][-1],-1500)
        self.assertEqual([c.observe(14) for _ in range(16)][-1],-100)
        for depth in (-1,17,True):
            with self.assertRaises(ValueError):
                c.observe(depth)


if __name__=="__main__":
    unittest.main()
