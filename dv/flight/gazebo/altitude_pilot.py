"""Bench receiver extension carrying native Gazebo pressure alongside pilot channels."""
from dataclasses import dataclass
import math

from receiver import CENTER, HIGH, LOW, Pilot, channel_frame, stick
from xbox_pilot import XINPUT, stick_position


@dataclass(frozen=True)
class AltitudeFrame:
    values: tuple

    def channels(self):
        return self.values

    def frame(self):
        return channel_frame(self.values)


class AltitudeRadio:
    def __init__(self, gamepad=None):
        self.gamepad = gamepad
        self.previous_x = None
        self.request = False
        self.pressure_stamp = None
        self.pressure_word = 0
        self.sample = 0
        self.pad_pressure = None
        self.height = self.speed = 0.
        self.stable_since = self.engaged_at = None
        self.on_entry = .5
        self.diagnostics = {}
        if gamepad:
            self.last_reading = None

    def measure(self, state):
        stamp = state["pressure_sim_ns"]
        if stamp is None:
            return
        age = state["sim_ns"] - stamp
        if age < 0:
            raise ValueError("barometer timestamp is in the future")
        if age >= 40_000_000 or stamp == self.pressure_stamp:
            # Keep the last transmitted token so delayed sensor messages cannot refresh the MCU watchdog.
            return
        if self.pressure_stamp is not None and stamp < self.pressure_stamp:
            raise ValueError("barometer timestamp went backwards")
        pressure = state["pressure_pa"]
        if not math.isfinite(pressure) or not 80000 <= pressure <= 110000:
            raise ValueError("pressure outside the bench sensor range")
        if self.pad_pressure is None:
            self.pad_pressure = pressure
        height = (self.pad_pressure - pressure) / 12.01
        if self.pressure_stamp is not None:
            dt = (stamp - self.pressure_stamp) * 1e-9
            self.speed += dt / (.14 + dt) * ((height - self.height) / dt - self.speed)
        self.height = height
        self.sample = (self.sample + 1) % 2048
        self.pressure_stamp, self.pressure_word = stamp, round(16 * pressure)

    def script(self, seconds):
        if seconds < 1:
            return "pad", Pilot(), False, 0.
        if seconds < 1.5:
            return "arm-low", Pilot(armed=True), False, 0.
        if self.engaged_at is None:
            # Automated pilot for takeoff only. After X the PC sends fixed stick
            # commands; only the MCU can change collective to track height.
            error = 3. - self.height
            throttle = max(.38, min(.57, .5 + .035 * error - .065 * self.speed))
            if self.pressure_stamp is not None and abs(error) < .1 and abs(self.speed) < .15:
                if self.stable_since is None:
                    self.stable_since = seconds
                elif seconds-self.stable_since >= .5:
                    self.engaged_at, self.on_entry = seconds, throttle
            else:
                self.stable_since = None
            if self.engaged_at is None:
                if seconds > 25:
                    raise TimeoutError(f"takeoff did not settle at 3 m (height={self.height:.2f}, speed={self.speed:.2f})")
                return "takeoff", Pilot(throttle=throttle, armed=True), False, 0.
        elapsed = seconds - self.engaged_at
        if elapsed < .3:
            return "engage", Pilot(throttle=self.on_entry, armed=True), True, 0.
        for end, phase, vertical in ((35.3,"hold",0.),(38.8,"climb",.6),
                (45.8,"hold-after-climb",0.),(49.3,"descend",-.6),(56.3,"hold-after-descend",0.),
                (57.1,"pressure-loss",0.),(57.75,"pressure-return",0.)):
            if elapsed < end:
                return phase, Pilot(armed=True), True, vertical
        return "disarm", Pilot(), False, 0.

    def pressure_channels(self):
        return (0x5a5 if self.pressure_stamp is not None else CENTER,
                self.pressure_word & 2047, self.pressure_word >> 11, self.sample)

    def sample_pilot(self, seconds, state):
        if self.gamepad:
            phase, pilot = self.gamepad(seconds)
            self.last_reading = self.gamepad.last_reading
            if pilot is None or not pilot.armed:
                self.previous_x, self.request = None, False
            if pilot is None:
                return phase, None
            raw = self.last_reading["raw"]
            if self.last_reading["profile"] == XINPUT:
                pressed = bool(raw[1] & 0x4000)
                axis = raw[5] / (32768. if raw[5] < 0 else 32767.)
            else:
                pressed = bool(raw[6] & 4)
                axis = (32767.5 - raw[1]) / 32767.5
            if pilot.armed and pressed and self.previous_x is False:
                self.request = not self.request
            self.previous_x = pressed
            request, vertical = self.request, stick_position(axis)
        else:
            phase, pilot, request, vertical = self.script(seconds)
        if phase != "pressure-loss":
            self.measure(state)
        channels = list(pilot.channels())
        channels[5:11] = (HIGH if request else LOW, stick(vertical), *self.pressure_channels())
        self.diagnostics = dict(pressure_sim_ns=self.pressure_stamp, pressure_raw=self.pressure_word)
        return phase, AltitudeFrame(tuple(channels))
