import unittest
from dataclasses import replace
from unittest.mock import patch

from check_vtol_adverse import evaluate, loss_checks
from receiver import channel_frame
from vtol_audit import Sample, WEIGHT_N


class AdverseOracleTest(unittest.TestCase):
    def test_decline_requires_supported_hover_on_both_sides_of_switch(self):
        hover = Sample(0, 5., 2., 0., 0., 0., (0., 0.), 0.,
                       (1350,1350,1280,1000,2000,1500,1500,1500,1500), True, False, True)
        samples = [replace(hover,stamp=i*2_000_000,request=600<=i<3000,armed=i<6000) for i in range(6001)]
        rows = [dict(airspeed_m_s=2.,linear_velocity=[0.,0.,0.])]*len(samples)
        def evaluate_wind():
            with patch("check_vtol_adverse.native_samples",return_value=iter(samples)):
                return evaluate(rows,"tailwind")
        checks,metrics = evaluate_wind()
        self.assertTrue(all(checks.values()))
        self.assertEqual(metrics["outcome"],"conversion declined or aborted")
        samples[850] = replace(samples[850],pulses=(1350,1350,1000,*hover.pulses[3:]))
        self.assertFalse(evaluate_wind()[0]["rear_off_only_with_wing_support"])
        samples[-20] = replace(samples[-20],horizontal_speed=3.)
        self.assertFalse(evaluate_wind()[0]["hovered_after_second_request"])
        rows[900] = dict(airspeed_m_s=0.,linear_velocity=[0.,0.,0.])
        self.assertFalse(evaluate_wind()[0]["actual_wind_observed"])

    def test_gnss_loss_must_be_on_the_wire(self):
        loss,end = 17_000,29_000
        cruise = Sample(0,5.,22.,22.,0.,4.,(90.,90.),WEIGHT_N,
                        (1150,1150,1000,2000,1000,1608,1608,1250,1250),True,True,True)
        hover = replace(cruise,speed=0.,tilt=(0.,0.),wing=0.,
                        pulses=(1350,1350,1280,1000,2000,1500,1500,1500,1500))
        samples = [cruise]*loss+[hover]*(end-loss)
        missing = channel_frame([992]*11+[1024]*4+[0]).hex()
        valid = channel_frame([992]*11+[1024]*4+[110]).hex()
        rows = [dict(radio=(valid if i<loss else missing) if i%10==0 else "") for i in range(end)]
        self.assertTrue(all(loss_checks(rows,samples,1000,end,5.)[0].values()))
        rows[loss+10] = dict(radio=valid)
        self.assertFalse(loss_checks(rows,samples,1000,end,5.)[0]["sustained_loss_on_receiver"])
        samples[loss:loss+250] = [cruise]*250
        self.assertFalse(loss_checks(rows,samples,1000,end,5.)[0]["immediate_rear_restoration"])


if __name__=="__main__":
    unittest.main()
