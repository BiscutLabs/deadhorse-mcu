"""An external, truth-fed pilot for the Gazebo transition visualization only.

The FPGA and RTL targets obtain every actuator pulse from the MCU instead.
"""
import math


G = 9.80665
MASS = 2.5
STAGES = ("hover", "tilt forward", "wing-borne", "back-transition", "recovered hover")
DURATION_S = 24


def clamp(value, low, high):
    return max(low, min(high, value))


def speed_schedule(t):
    """Prescribed forward speed and its derivative, with gentle endpoints."""
    if t < 1:
        return STAGES[0], 0, 0
    if t < 8:
        stage, initial, delta, u, duration = STAGES[1], 0, 18, (t-1)/7, 7
    elif t < 11:
        return STAGES[2], 18, 0
    elif t < 21:
        stage, initial, delta, u, duration = STAGES[3], 18, -18, (t-11)/10, 10
    else:
        return STAGES[4], 0, 0
    return stage, initial + delta*u*u*(3-2*u), delta*6*u*(1-u)/duration


def panel_force(u, w, area, deflection, cosine=1.):
    normal_flow = w*cosine
    speed = math.hypot(u, normal_flow)
    if speed < 1.e-6:
        return 0., 0.
    alpha = math.atan2(-normal_flow, u)
    lift = clamp(4.2*(alpha + .5*deflection), -1.1, 1.1) if u > 0 else 0.
    drag = .035 + .09*lift*lift + .9*math.sin(alpha)**2
    scale = .5*1.225*speed*area
    return scale*(-lift*normal_flow-drag*u), scale*cosine*(lift*u-drag*normal_flow)


class TransitionPilot:
    """Writes nine virtual PWM pulses, using simulator truth and nominal loads."""
    def __init__(self):
        self.last = None
        self.speed_integral = 0.
        self.front_force = MASS*G*5/7
        self.rear_force = MASS*G*2/7
        self.tilt = 0.

    def command(self, t, state):
        stage, speed_cmd, accel_feedforward = speed_schedule(t)
        x, y, z = state["position"]
        if self.last is None:
            dt, vx, vy, vz = .01, 0., 0., 0.
        else:
            stamp, old_x, old_y, old_z = self.last
            dt = t-stamp
            vx, vy, vz = (x-old_x)/dt, (y-old_y)/dt, (z-old_z)/dt
        self.last = (t, x, y, z)
        qw, qx, qy, qz = state["quaternion_wxyz"]
        pitch = math.asin(clamp(2*(qw*qy-qz*qx), -1, 1))
        rate = state["gyro"][1]
        c, s = math.cos(pitch), math.sin(pitch)
        u, w = c*vx-s*vz, s*vx+c*vz
        error = speed_cmd-vx
        self.speed_integral = clamp(self.speed_integral + error*dt, -4, 4)
        ax = accel_feedforward + 1.4*error + .3*self.speed_integral
        az = 4*(3-z) - 3.4*vz
        # Positive FLU pitch turns the nose down. Extra nose-up attitude
        # lets vertical rotors brake the ground track during back-transition.
        cruise_incidence = .122 * clamp(speed_cmd/8, 0, 1)
        desired_pitch = -max(cruise_incidence, clamp(-ax/G, 0, .38))
        pitch_moment = .15*(32*(desired_pitch-pitch)-9*rate)
        bx = MASS*(c*ax-s*(G+az))
        bz = MASS*(s*ax+c*(G+az))
        wing_x, wing_z = panel_force(u, w+.04*rate, .24, 0)
        bx -= wing_x - .5*1.225*.012*abs(u)*u
        bz -= wing_z - .5*1.225*.060*abs(w)*w
        pitch_moment -= .04*wing_z
        # Compensate in-plane rotor drag estimated from the previous pulses.
        st, ct = math.sin(self.tilt), math.cos(self.tilt)
        normal_velocity = u*ct-w*st
        drag_x = -.015*(self.front_force*normal_velocity*ct + self.rear_force*u)
        drag_z = .015*self.front_force*normal_velocity*st
        bx -= drag_x
        bz -= drag_z
        pitch_moment -= .05*drag_x-.12*drag_z
        # Search the symmetric ruddervator positions for the smallest surface
        # correction consistent with nonnegative available motor forces.
        best = None
        for degrees in range(-25, 26):
            tail = math.radians(degrees)
            tx, tz = panel_force(u+.08*rate, w+.42*rate, .042, tail, math.cos(math.radians(35)))
            fx, fz = bx-tx, bz-tz
            rear = (pitch_moment-.08*tx-.42*tz-.05*fx+.12*fz)/.42
            front_z = fz-rear
            violation = max(0, -rear, rear-25, -front_z, math.hypot(fx, max(0,front_z))-50)
            cost = violation*100 + abs(degrees)*.005
            if best is None or cost < best[0]:
                best = cost, tx, tz, rear, fx, front_z, degrees
        _, _, _, rear, front_x, front_z, degrees = best
        self.tilt = math.atan2(max(0, front_x), max(0, front_z))
        self.front_force = clamp(math.hypot(max(0, front_x), max(0, front_z)), 0, 50)
        self.rear_force = clamp(rear, 0, 25)
        front_pwm = 1000 + 20*self.front_force
        rear_pwm = 1000 + 40*self.rear_force
        travel = self.tilt*2000/math.pi
        tail_pwm = 1500+degrees*450/25
        pulses = [front_pwm,front_pwm,rear_pwm,1000+travel,2000-travel,1500,1500,tail_pwm,tail_pwm]
        return pulses, dict(stage=stage, height_m=z, airspeed_m_s=state["airspeed_m_s"],
                            forward_speed_m_s=vx, vertical_speed_m_s=vz,
                            pitch_deg=math.degrees(pitch), commanded_tilt_deg=math.degrees(self.tilt),
                            observed_tilt_deg=[math.degrees(angle) for angle in state["tilt_rad"]],
                            wing_vertical_force_N=state["wing_vertical_force_N"], target_speed_m_s=speed_cmd)


def assess_transition(rows):
    timeline = []
    for stage in STAGES:
        phase = [row for row in rows if row["transition"]["stage"] == stage]
        if not phase:
            continue
        samples = [row["transition"] for row in phase]
        timeline.append(dict(stage=stage, start_s=phase[0]["before"]["sim_ns"]*1e-9,
                             end_s=phase[-1]["after"]["sim_ns"]*1e-9,
                             min_height_m=min(s["height_m"] for s in samples),
                             max_height_m=max(s["height_m"] for s in samples),
                             terminal_speed_m_s=samples[-1]["airspeed_m_s"],
                             terminal_commanded_tilt_deg=samples[-1]["commanded_tilt_deg"],
                             terminal_observed_tilt_deg=samples[-1]["observed_tilt_deg"],
                             terminal_wing_weight_fraction=samples[-1]["wing_vertical_force_N"]/(MASS*G)))
    cruise = [r["transition"] for r in rows if r["transition"]["stage"] == STAGES[2]]
    settled = [r["transition"] for r in rows if r["transition"]["stage"] == STAGES[4]][-100:]
    checks = dict(all_stages=len(timeline) == len(STAGES),
                  altitude_maintained=all(2 < r["transition"]["height_m"] < 4 for r in rows),
                  wing_borne=bool(cruise) and all(s["airspeed_m_s"] > 15 and min(s["observed_tilt_deg"]) > 70
                                                 and s["wing_vertical_force_N"] > .75*MASS*G for s in cruise),
                  recovered_hover=len(settled) == 100 and all(s["airspeed_m_s"] < .5 and max(s["observed_tilt_deg"]) < 5
                                                      and abs(s["height_m"]-3)<.2 for s in settled))
    return dict(passed=all(checks.values()), checks=checks, timeline=timeline, metrics={
        "command_source": "Gazebo host truth-fed scripted pilot",
        "distance_m": rows[-1]["after"]["position"][0]-rows[0]["before"]["position"][0]})
