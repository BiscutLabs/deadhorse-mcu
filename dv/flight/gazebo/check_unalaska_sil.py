"""Closed-loop Gazebo DART SIL test for Unalaska 750 mm tilt-tail tricopter VTOL."""
import argparse
import json
import math
import sys
from collections import deque
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "dv/flight/gazebo"))

from assisted_pilot import AssistedRadio
from board_link import bmi_counts
from live_plant import LivePlant, PORT
from rtl_link import ControllerProcess
from runtime import BUILD, inside

RC_LOW, RC_MID, RC_HIGH = 172, 992, 1811


def quat_body_axes(q):
    w, x, y, z = q
    bx = (1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y))
    by = (2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x))
    bz = (2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y))
    return bx, by, bz


def clamp_rc(v):
    return max(RC_LOW, min(RC_HIGH, int(round(RC_MID + v * (RC_HIGH - RC_MID)))))


class UnalaskaScenario:
    def __init__(self):
        self.radio = AssistedRadio(vtol=True)
        self.vtol_high = False
        self.y_toggled_fwd = False
        self.y_toggled_ret = False
        self.phase = "idle"
        self.t_fw_enter = None
        self.t_inv_done = None
        self.t_loop_done = None
        self.t_fast_done = None
        self.t_return_start = None
        self.t_hover_settled = None
        self.t_reset_start = None
        self.reset_pos_err = 999.0
        self.post_reset_max_z = 0.0
        self.max_yaw_left = 0.0
        self.min_bz_z = 1.0
        self.max_bx_z = 0.0
        self.max_speed = 0.0
        self.trans_bank_seen = 0.0
        self.fw_ticks = 0
        self.fw_violations = []
        self.fast_gy = []
        self.post_hover_gy = []
        self.min_trans_z = 999.0
        self.yaw_swivel_seen = 0.0

    def sample(self, t, state, last_pwm):
        pos = state["position"]
        vel = state["linear_velocity"]
        q = state["quaternion_wxyz"]
        bx, by, bz = quat_body_axes(q)
        speed = math.hypot(vel[0], vel[1], vel[2])
        u_body = vel[0] * bx[0] + vel[1] * bx[1] + vel[2] * bx[2]
        yaw = math.atan2(bx[1], bx[0])
        roll = math.atan2(by[2], bz[2])

        ch = [RC_MID] * 16
        ch[2] = RC_LOW  # throttle/vtol toggle
        ch[4] = RC_LOW  # disarm
        ch[5] = 1680    # XBOX_ACRO_CHANNEL
        ch[6] = RC_MID  # vertical/pusher throttle

        if t < 0.8:
            self.phase = "idle"
        elif t < 1.2:
            self.phase = "arm"
            ch[4] = RC_HIGH
        elif t < 5.5:
            self.phase = "hover-climb"
            ch[4] = RC_HIGH
            ch[6] = clamp_rc(0.95 if pos[2] < 3.6 else 0.0)
        elif t < 7.5:
            self.phase = "hover-yaw-left"
            ch[4] = RC_HIGH
            ch[3] = clamp_rc(0.70)
            self.max_yaw_left = max(self.max_yaw_left, yaw)
        elif t < 9.5:
            self.phase = "hover-yaw-center"
            ch[4] = RC_HIGH
            ch[3] = clamp_rc(-0.70 if yaw > 0.08 else 0.0)
        elif t < 11.0:
            self.phase = "hover-settle"
            ch[4] = RC_HIGH
        elif self.t_return_start is None:
            ch[4] = RC_HIGH
            if not self.y_toggled_fwd:
                self.vtol_high = True
                self.y_toggled_fwd = True
            ch[2] = RC_HIGH if self.vtol_high else RC_LOW

            # Detect pure fixed-wing latch (front motors OFF, tail locked 90 deg back, wing-borne speed)
            in_fw = (last_pwm[0] == 1000 and last_pwm[1] == 1000 and last_pwm[3] == 2000 and u_body >= 13.0)
            if in_fw and self.t_fw_enter is None:
                self.t_fw_enter = t

            if self.t_fw_enter is None:
                self.phase = "transition-fwd"
                # Test early transition bank authority once moving > 3.5 m/s
                if 3.5 < u_body < 12.5:
                    ch[0] = clamp_rc(0.45)
                    self.trans_bank_seen = max(self.trans_bank_seen, abs(roll))
            else:
                dt_fw = t - self.t_fw_enter
                self.max_speed = max(self.max_speed, speed)
                if dt_fw < 2.5:
                    self.phase = "fw-cruise-settle"
                elif dt_fw < 5.5:
                    self.phase = "fw-fast-pass"
                    ch[6] = clamp_rc(0.85)  # RT throttle boost > 24 m/s
                elif dt_fw < 8.0:
                    self.phase = "fw-fast-handsoff"
                    # Hands-off pitch oscillation check at high speed
                    ch[6] = clamp_rc(0.60)
                elif dt_fw < 10.5:
                    self.phase = "fw-pullup-vertical"
                    ch[6] = clamp_rc(1.0)
                    if bx[2] < 0.85:
                        ch[1] = clamp_rc(-0.85)  # pull back stick = nose up
                    self.max_bx_z = max(self.max_bx_z, bx[2])
                elif dt_fw < 12.5:
                    self.phase = "fw-level-after-pullup"
                    if bx[2] > 0.15:
                        ch[1] = clamp_rc(0.55)
                elif dt_fw < 15.0:
                    self.phase = "fw-roll-inverted"
                    if bz[2] > -0.90:
                        ch[0] = clamp_rc(0.85)
                    self.min_bz_z = min(self.min_bz_z, bz[2])
                elif dt_fw < 17.5:
                    self.phase = "fw-hold-inverted"
                    self.min_bz_z = min(self.min_bz_z, bz[2])
                else:
                    self.t_return_start = t
                    self.return_start_bz = bz[2]
                    self.return_start_z = pos[2]
                    self.vtol_high = False
                    ch[2] = RC_LOW
                    self.phase = "return-from-inverted"
        else:
            ch[4] = RC_HIGH
            ch[2] = RC_LOW
            dt_ret = t - self.t_return_start
            if self.t_hover_settled is None:
                self.phase = "return-from-inverted"
                if dt_ret > 4.0 and speed < 0.45 and bz[2] > 0.95 and last_pwm[3] <= 1050 and last_pwm[0] > 1100:
                    self.t_hover_settled = t
            elif t - self.t_hover_settled < 2.0:
                self.phase = "hover-post-return-climb"
                ch[6] = clamp_rc(0.85)
            elif t - self.t_hover_settled < 5.0:
                self.phase = "hover-post-return-hold"
            else:
                if self.t_reset_start is None:
                    self.t_reset_start = t
                dt_rst = t - self.t_reset_start
                if dt_rst < 0.25:
                    self.phase = "sim-reset-menu"
                    ch[4] = RC_LOW
                    ch[5] = 300
                elif dt_rst < 0.90:
                    self.phase = "sim-reset-pad"
                    ch[4] = RC_LOW
                elif dt_rst < 1.25:
                    self.phase = "sim-reset-arm"
                    ch[4] = RC_HIGH
                elif dt_rst < 3.60:
                    self.phase = "sim-reset-climb"
                    ch[4] = RC_HIGH
                    ch[6] = clamp_rc(0.85)
                else:
                    self.phase = "disarm-final"
                    ch[4] = RC_LOW

        # Pack altitude and position/velocity using AssistedRadio's exact CRSF framing
        return self.phase, self.radio.frame_for(ch, state).frame()


def run_guest(folder, exe, token):
    with ExitStack() as stack:
        controller = ControllerProcess([str(exe)], folder, "rt-controller", {}, local=True)
        stack.callback(controller.close)
        controller.start()
        plant = LivePlant(folder, gui=False, navigation=True, airframe="unalaska")
        plant.token = token
        plant.connect(PORT)
        stack.callback(plant.sock.close)

        history = deque(plant.recv() for _ in range(30))
        prev = history[-1]["seq"]
        scenario = UnalaskaScenario()
        last_pwm = [1000, 1000, 1500, 1000, 1500, 1500, 1500, 1500, 1500]
        last_phase = None
        finish = None

        for tick in range(35_000):  # up to 70 s sim time
            state = plant.recv(1.0)
            if state["seq"] != prev + 1:
                raise RuntimeError("dropped Gazebo state")
            prev = state["seq"]
            sample = history.popleft()
            history.append(state)
            axes = bmi_counts(sample["accel"], sample["gyro"])
            t = tick * 0.002

            frame = b""
            if tick % 10 == 0:
                receiver_state = history[-1 - 16]
                phase, frame = scenario.sample(t, receiver_state, last_pwm)
                if phase != last_phase or tick % 1000 == 0 or (phase == "transition-fwd" and tick % 150 == 0):
                    if phase == "sim-reset-menu" and last_phase != "sim-reset-menu":
                        plant.reset_aircraft()
                    last_phase = phase
                    pos = state["position"]
                    vel = state["linear_velocity"]
                    spd = math.hypot(*vel)
                    bx, _, bz = quat_body_axes(state["quaternion_wxyz"])
                    print(f"t={t:5.2f}s {phase:28s} pos=({pos[0]:6.1f},{pos[1]:6.1f},{pos[2]:5.1f}) spd={spd:5.1f} bx_z={bx[2]:+.2f} bz_z={bz[2]:+.2f} pwm={last_pwm[:7]}", flush=True)
                    if phase == "disarm-final" and finish is None:
                        finish = tick + 200

            idx, *widths = controller.fields((*axes, frame.hex() or "-"))
            if idx != tick or len(widths) != 9:
                raise RuntimeError("bad controller reply")
            last_pwm = widths
            if tick % 2 == 0:
                plant.pwm(tick // 2 + 1, widths)

            # Collect live metrics
            if scenario.phase == "hover-yaw-left":
                scenario.yaw_swivel_seen = max(scenario.yaw_swivel_seen, abs(widths[4] - 1500))
            if scenario.phase in ("transition-fwd", "fw-cruise-settle"):
                scenario.min_trans_z = min(scenario.min_trans_z, state["position"][2])
            if scenario.phase == "fw-fast-handsoff":
                scenario.fast_gy.append(state["angular_velocity"][1])
            if scenario.phase == "hover-post-return-hold":
                scenario.post_hover_gy.append(state["angular_velocity"][1])
            if scenario.phase == "sim-reset-pad":
                p = state["position"]
                scenario.reset_pos_err = min(scenario.reset_pos_err, math.hypot(p[0], p[1], p[2] - 0.1))
            if scenario.phase == "sim-reset-climb":
                scenario.post_reset_max_z = max(scenario.post_reset_max_z, state["position"][2])
            bx_now, _, bz_now = quat_body_axes(state["quaternion_wxyz"])
            vel_now = state["linear_velocity"]
            u_body_now = vel_now[0] * bx_now[0] + vel_now[1] * bx_now[1] + vel_now[2] * bx_now[2]
            in_recovery = (scenario.phase == "return-from-inverted" and bz_now[2] < 0.70 and u_body_now > 9.5)
            if (scenario.t_fw_enter is not None and scenario.t_return_start is None) or in_recovery:
                # Every single tick in fixed-wing AND inverted recovery MUST have ZERO tilt-vectoring
                # AND reversed rear pusher spin (widths[2] <= 1500)!
                scenario.fw_ticks += 1
                if widths[0] != 1000 or widths[1] != 1000 or widths[2] > 1500 or widths[3] != 2000 or widths[4] != 1500:
                    if len(scenario.fw_violations) < 5:
                        scenario.fw_violations.append((t, scenario.phase, widths[:7]))

            if tick == finish:
                break

        gy_p2p = (max(scenario.fast_gy) - min(scenario.fast_gy)) if scenario.fast_gy else 999.0
        post_gy_p2p = (max(scenario.post_hover_gy) - min(scenario.post_hover_gy)) if scenario.post_hover_gy else 999.0
        summary = dict(
            completed=(finish is not None),
            t_fw_enter=scenario.t_fw_enter,
            t_return_start=scenario.t_return_start,
            t_hover_settled=scenario.t_hover_settled,
            max_yaw_left_deg=round(math.degrees(scenario.max_yaw_left), 1),
            yaw_swivel_us=scenario.yaw_swivel_seen,
            min_trans_z_m=round(scenario.min_trans_z, 2),
            trans_bank_deg=round(math.degrees(scenario.trans_bank_seen), 1),
            max_speed_m_s=round(scenario.max_speed, 2),
            fast_handsoff_gy_p2p_rad_s=round(gy_p2p, 3),
            post_hover_gy_p2p_rad_s=round(post_gy_p2p, 3),
            reset_pad_err_m=round(scenario.reset_pos_err, 3),
            post_reset_climb_z_m=round(scenario.post_reset_max_z, 2),
            min_bz_z_inverted=round(scenario.min_bz_z, 3),
            max_bx_z_pullup=round(scenario.max_bx_z, 3),
            fw_ticks_checked=scenario.fw_ticks,
            zero_tilt_vectoring_violations=scenario.fw_violations,
        )
        print("SUMMARY:", json.dumps(summary, indent=2), flush=True)
        assert summary["completed"], "Scenario did not finish all phases"
        assert summary["yaw_swivel_us"] >= 80, f"Tail yaw swivel too small: {summary['yaw_swivel_us']}"
        assert summary["max_yaw_left_deg"] >= 20.0, f"Hover yaw too small: {summary['max_yaw_left_deg']}"
        assert summary["min_trans_z_m"] >= 1.5, f"Low-altitude transition dropped too low: {summary['min_trans_z_m']}"
        assert summary["trans_bank_deg"] >= 5.0, f"Low-speed transition bank too small: {summary['trans_bank_deg']}"
        assert summary["max_speed_m_s"] >= 22.0, f"Fast pass too slow: {summary['max_speed_m_s']}"
        assert summary["fast_handsoff_gy_p2p_rad_s"] <= 0.35, f"High-speed pitch oscillation: {summary['fast_handsoff_gy_p2p_rad_s']}"
        assert summary["post_hover_gy_p2p_rad_s"] <= 0.35, f"Post-return hover pitch oscillation: {summary['post_hover_gy_p2p_rad_s']}"
        assert summary["reset_pad_err_m"] <= 0.05, f"Menu sim-reset did not return to pad: {summary['reset_pad_err_m']}"
        assert summary["post_reset_climb_z_m"] >= 1.5, f"Post-reset takeoff failed: {summary['post_reset_climb_z_m']}"
        assert summary["min_bz_z_inverted"] <= -0.75, f"Did not roll inverted: {summary['min_bz_z_inverted']}"
        assert summary["max_bx_z_pullup"] >= 0.65, f"Did not pull up vertical: {summary['max_bx_z_pullup']}"
        assert summary["fw_ticks_checked"] >= 5000, f"Too few FW ticks: {summary['fw_ticks_checked']}"
        assert len(summary["zero_tilt_vectoring_violations"]) == 0, f"TILT VECTORING DETECTED: {summary['zero_tilt_vectoring_violations']}"
        print("PASS: Unalaska SIL passed all hover, transition, 3D aero, recovery, and ZERO tilt-vectoring checks!")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--firmware", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--guest-token", type=int)
    args = p.parse_args()
    folder = args.output.resolve()
    exe = args.firmware.resolve() / "rt-sil"
    if args.guest_token is not None:
        return run_guest(folder, exe, args.guest_token)
    folder.mkdir(parents=True, exist_ok=True)
    plant = LivePlant(folder, gui=False, navigation=True, airframe="unalaska")
    try:
        plant.start_server(publish_port=False)
        plant.runtime.execute(
            "python3", "-B", inside(Path(__file__)),
            "--firmware", inside(args.firmware.resolve()),
            "--output", inside(folder),
            "--guest-token", str(plant.token),
        )
    finally:
        plant.close()


if __name__ == "__main__":
    main()
