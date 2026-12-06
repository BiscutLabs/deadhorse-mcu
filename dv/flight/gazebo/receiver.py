"""Model a receiver that sends CRSF RC_CHANNELS_PACKED over the MCU's UART1."""
from dataclasses import dataclass
import math


LOW = 172
CENTER = 992
HIGH = 1811
SIM_RESET_CHANNEL = 300


def crc8(data):
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = ((value << 1) ^ (0xd5 if value & 0x80 else 0)) & 0xff
    return value


def channel_frame(channels):
    if len(channels) != 16 or any(not isinstance(v, int) or not 0 <= v <= 2047 for v in channels):
        raise ValueError("expected sixteen unsigned 11-bit channels")
    bits = sum(value << (11 * index) for index, value in enumerate(channels))
    body = bytes([0x16]) + bits.to_bytes(22, "little")
    return bytes([0xc8, 24]) + body + bytes([crc8(body)])


def stick(value):
    if not math.isfinite(value) or not -1 <= value <= 1:
        raise ValueError("stick position outside [-1, 1]")
    span = CENTER - LOW if value < 0 else HIGH - CENTER
    return CENTER + round(value * span)


@dataclass(frozen=True)
class Pilot:
    roll: float = 0
    pitch: float = 0
    throttle: float = 0
    yaw: float = 0
    armed: bool = False

    def channels(self):
        return (stick(self.roll), stick(self.pitch), stick(self.throttle * 2 - 1),
                stick(self.yaw), HIGH if self.armed else LOW, *([CENTER] * 11))

    def frame(self):
        return channel_frame(self.channels())


@dataclass(frozen=True)
class AssistedDemand:
    right: float = 0.
    forward: float = 0.
    yaw_left: float = 0.
    climb: float = 0.
    armed: bool = False
    cruise_requested: bool = False
    y_button_level: bool | None = None
    acro: bool = False
    sim_reset: bool = False

    def channels(self):
        bit = self.cruise_requested if self.y_button_level is None else self.y_button_level
        mode = HIGH if self.armed and bit else LOW
        if not self.armed and self.sim_reset:
            mode_channel = SIM_RESET_CHANNEL
        else:
            mode_channel = HIGH if self.y_button_level is None else (1680 if self.acro else 1760)
        return (stick(self.right), stick(self.forward), mode, stick(self.yaw_left),
                  HIGH if self.armed else LOW, mode_channel,
                  stick(self.climb), *([CENTER] * 9))


def scripted_pilot(seconds):
    """A radio test sequence in wall time. Silence exercises receiver loss."""
    if seconds < 1:
        return "disarmed", Pilot()
    if seconds < 1.4:
        return "arm-low", Pilot(armed=True)
    if seconds < 2:
        return "takeoff", Pilot(throttle=.55, armed=True)
    if seconds < 3:
        return "hover", Pilot(throttle=.5, armed=True)
    for start, label, controls in (
        (3, "roll-positive", {"roll": .15}),
        (3.5, "roll-negative", {"roll": -.15}),
        (4, "pitch-positive", {"pitch": .12}),
        (4.5, "pitch-negative", {"pitch": -.12}),
        (5, "yaw-positive", {"yaw": .12}),
        (5.5, "yaw-negative", {"yaw": -.12}),
    ):
        if seconds < start + .5:
            return label, Pilot(throttle=.5, armed=True, **controls)
    if seconds < 7:
        return "hover-recover", Pilot(throttle=.5, armed=True)
    if seconds < 8:
        return "receiver-loss", None
    if seconds < 9:
        return "reconnect-high", Pilot(throttle=.5, armed=True)
    return "disarmed", Pilot()
