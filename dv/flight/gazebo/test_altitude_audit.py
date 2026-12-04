"""Offline controls for the altitude acceptance scorer; no fixture, GUI or serial dependency."""
import math
import unittest

from altitude_audit import NS, PHASES, STEP, pin_cutoff, pressure_payload, score, trajectory
from receiver import channel_frame


# Physical pilot times are inputs to this synthetic capture. The trajectory uses
# different equations from the firmware and Gazebo plugin.
SECONDS = (0, 1, 2, 6, 6.3, 41.3, 44.8, 51.8, 55.3, 62.3, 63.1, 63.75, 64)
PHASE_NS = dict(zip(PHASES, (round(t*NS) for t in SECONDS)))
EPOCH = 0xffff0000


def state_at(t):
    if t < 2:
        return .2, 0
    if t < 6:
        return .2 + .75*(t-2), .75
    if t < 41.3:
        return 3.2, 0
    if t < 44.8:
        return 3.2 + .4*(t-41.3), .4
    if t < 51.8:
        return 4.6, 0
    if t < 55.3:
        return 4.6 - .4*(t-51.8), -.4
    return 3.2, 0


def events(mutation=None):
    phases = iter(PHASES)
    phase = next(phases)
    next_phase = next(phases)
    native_stamp = sent_stamp = None
    raw = sample = radio = 0
    for i in range(32003):
        t = i*STEP
        us = (EPOCH + t//1000) & 0xffffffff
        if next_phase and t >= PHASE_NS[next_phase]:
            phase, next_phase = next_phase, next(phases,None)
        z, v = state_at(t/NS)
        if i % 10 == 0:
            native_stamp = t
            # Hydrostatic near-pad approximation, independent of the audit's lapse-rate formula.
            pa = 101325*math.exp(-z/8434.5) + (5 if mutation == "pressure_bias" else 0)
        yield dict(kind="plant", input_seq=i+1, state=dict(sim_ns=t, position=[0,0,z], linear_velocity=[0,0,v],
                                                           pressure_sim_ns=native_stamp, pressure_pa=pa))
        yield dict(kind="spi", seq=i+1, start_us=us)
        if i%10 == 0:
            radio += 1
            if phase != "pressure-loss" and sent_stamp != native_stamp:
                sent_stamp = native_stamp
                sample = (sample+1)%2048
                raw = round(16*pa)
            arm = phase not in ("pad","disarm","shutdown")
            c = [992]*16
            c[2:11] = [992 if phase in ("takeoff","engage") else 172, 992, 1811 if arm else 172,
                       992 if phase == "shutdown" else 1811 if phase in PHASES[3:11] else 172,
                       {"climb":1483,"descend":500}.get(phase,992), 0x5a5, raw%2048, raw//2048, sample]
            if phase == "climb" and mutation == "wrong_stick":
                c[6] = 500
            if phase == "hold" and mutation == "wrong_pressure_wire":
                c[8] ^= 1
            yield dict(kind="pilot", seq=radio, phase=phase, pressure_sim_ns=sent_stamp, pressure_raw=raw)
            yield dict(kind="rc", seq=radio, start_us=us, frame=channel_frame(c).hex())
        if i%2 == 0 and not (mutation == "missing_pwm" and 7*NS <= t < 7*NS+12_000_000):
            # Last fresh UART frame at 62.28 s, all nine cut 300 ms later.
            enabled = 2*NS <= t < 62_580_000_000
            motor = 1001 if phase == "hold" and mutation == "idle_motors" else 1350
            yield dict(kind="pwm", rise_us=us, oe_mask=511 if enabled else 0, valid_mask=511 if enabled else 0,
                       width_us=[motor]*3+[1500]*6 if enabled else [0]*9)


class AltitudeAuditTests(unittest.TestCase):
    def test_synthetic_capture_wraps_timestamps_and_pressure(self):
        checks, numbers = score(events(),EPOCH)
        self.assertTrue(all(checks.values()), checks)
        self.assertEqual(numbers["inside_quarter_m_samples"],15000)
        self.assertEqual(numbers["pins"]["cutoff_us"],300000)

    def test_native_pressure_bias_even_with_consistent_uart(self):
        checks, _ = score(events("pressure_bias"),EPOCH)
        self.assertFalse(checks["native_pressure_truth"])

    def test_all_idle_motors_with_enabled_pins_and_apparent_hover(self):
        checks, numbers = score(events("idle_motors"),EPOCH)
        self.assertTrue(checks["hold_all_nine_pins"] and checks["altitude_hold_30s"])
        self.assertEqual(numbers["pins"]["min_three_motor_sum_us"],3003)
        self.assertFalse(checks["zero_trigger_nonidle_motor_pwm"])

    def test_incorrect_physical_inputs_and_missing_outputs(self):
        for mutation, msg in (("wrong_stick","vertical"), ("wrong_pressure_wire","pressure tag or data"),
                              ("missing_pwm","PWM pin observation gap")):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError,msg):
                score(events(mutation),EPOCH)

    def test_stale_data_cannot_be_refreshed_by_counter(self):
        c = [0]*16
        c[7:11] = [0x5a5,42,800,12]
        raw = 42+800*2048
        with self.assertRaisesRegex(ValueError,"sequence"):
            pressure_payload(c,200,raw,(200,raw,11))

    def test_exact_fraction_and_wrong_maneuver(self):
        times = list(range(0,64*NS,STEP))
        z, v = map(list,zip(*(state_at(t/NS) for t in times)))
        for n in (750,751):
            start = (PHASE_NS["engage"]+3*NS)//STEP
            z[start:start+n] = [3.46]*n
            checks, _ = trajectory(times,z,v,PHASE_NS)
            self.assertEqual(checks["altitude_hold_30s"], n == 750)
        for i in range(PHASE_NS["climb"]//STEP, PHASE_NS["descend"]//STEP+1):
            z[i] = 3.2
        checks,_ = trajectory(times,z,v,PHASE_NS)
        self.assertFalse(checks["climb_and_stick_release"])

    def test_cutoff_early_late_and_reenabled(self):
        phases = dict(engage=4000, hold=8000, climb=24000,
                      **{"pressure-loss":40000, "pressure-return":840000}, disarm=1500000)
        for cutoff, enabled_later in ((312000,False),(360000,False),(324000,True)):
            pwm = []
            for t in range(4000,1512000,4000):
                oe = 511 if t < cutoff or enabled_later and t >= phases["pressure-return"] else 0
                pwm.append((t,oe,oe,4050 if oe else 0))
            checks,_ = pin_cutoff(pwm,phases,24000)
            self.assertFalse(all(checks.values()),checks)


if __name__ == "__main__":
    unittest.main()
