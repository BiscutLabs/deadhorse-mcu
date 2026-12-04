"""Position-assisted radio demands and an external 10 Hz GNSS bench transport."""
import math

from altitude_pilot import AltitudeFrame, AltitudeRadio
from receiver import AssistedDemand


ARMED = AssistedDemand(armed=True)
DISARMED = AssistedDemand()
# Each command is open-loop pilot input. No simulator state selects a command.
SCENARIO = (
    ("pad", 1., DISARMED), ("arm", 1.2, ARMED),
    ("climb", 4., AssistedDemand(climb=.65, armed=True)), ("hover", 8., ARMED),
    ("forward", 3., AssistedDemand(forward=.5, armed=True)), ("brake-forward", 5., ARMED),
    ("back", 3., AssistedDemand(forward=-.5, armed=True)), ("brake-back", 5., ARMED),
    ("right", 3., AssistedDemand(right=.5, armed=True)), ("brake-right", 5., ARMED),
    ("left", 3., AssistedDemand(right=-.5, armed=True)), ("brake-left", 5., ARMED),
    ("yaw", 3., AssistedDemand(yaw_left=-.6, armed=True)), ("brake-yaw", 5., ARMED),
    ("forward-rotated", 3., AssistedDemand(forward=.5, armed=True)), ("brake-rotated", 5., ARMED),
    ("descend", 2., AssistedDemand(climb=-.5, armed=True)), ("brake-descend", 5., ARMED),
    ("disarm", 3., DISARMED), ("rearm-pad", 1., ARMED),
    ("relaunch", 2., AssistedDemand(climb=.6, armed=True)), ("receiver-loss", .5, None),
    ("reconnect", 1., ARMED),
)


REVERSALS = (
    ("pad", 1., DISARMED), ("arm", 1.2, ARMED), ("climb", 4., AssistedDemand(climb=.65,armed=True)),
    ("hover", 4., ARMED),
    ("full-right", 3., AssistedDemand(right=1.,armed=True)), ("full-left", 4., AssistedDemand(right=-1.,armed=True)),
    ("neutral-left", 5., ARMED), ("full-forward", 3., AssistedDemand(forward=1.,armed=True)),
    ("full-back", 4., AssistedDemand(forward=-1.,armed=True)), ("neutral-back", 5., ARMED),
    ("full-left-again", 3., AssistedDemand(right=-1.,armed=True)),
    ("full-right-again", 4., AssistedDemand(right=1.,armed=True)), ("neutral-right", 5., ARMED),
)


def scripted(seconds, scenario=SCENARIO):
    end = 0.
    for label, duration, demand in scenario:
        end += duration
        if seconds < end:
            return label, demand
    return "disarm-final", DISARMED


class AssistedRadio:
    def __init__(self, gamepad=None, scenario=SCENARIO):
        self.gamepad = gamepad
        self.scenario = scenario
        self.pressure = AltitudeRadio()
        self.gnss_stamp = None
        self.gnss_counter = 0
        self.gnss_word = (1024, 1024, 1024, 1024, 0)
        self.diagnostics = {}
        if gamepad:
            self.last_reading = None

    def measure_fix(self, state):
        stamp = state["gnss_sim_ns"]
        if stamp is None or stamp == self.gnss_stamp:
            return
        age = state["sim_ns"] - stamp
        if age < 0 or (self.gnss_stamp is not None and stamp < self.gnss_stamp):
            raise ValueError("invalid native GNSS clock")
        if age >= 150_000_000:
            return
        self.gnss_stamp = stamp
        scaled = (state["gnss_east_m"] / .04, state["gnss_north_m"] / .04,
                  state["gnss_east_m_s"] / .01, state["gnss_north_m_s"] / .01)
        # Endpoints are reserved. Never turn an out-of-range fix into a stationary edge.
        if not all(math.isfinite(v) and 0 < round(v)+1024 < 2047 for v in scaled):
            self.gnss_word = (1024, 1024, 1024, 1024, 0)
            return
        self.gnss_counter = self.gnss_counter % 2047 + 1
        self.gnss_word = (*[1024+round(v) for v in scaled], self.gnss_counter)

    def sample_pilot(self, seconds, state):
        if self.gamepad:
            phase, demand = self.gamepad(seconds)
            self.last_reading = self.gamepad.last_reading
        else:
            phase, demand = scripted(seconds, self.scenario)
        if demand is None:
            return phase, None
        return phase, self.frame_for(demand.channels(), state)

    def frame_for(self, channels, state):
        self.pressure.measure(state)
        self.measure_fix(state)
        self.diagnostics = dict(pressure_sim_ns=self.pressure.pressure_stamp, pressure_raw=self.pressure.pressure_word,
                                gnss_sim_ns=self.gnss_stamp, gnss_word=self.gnss_word)
        return AltitudeFrame((*channels[:7], *self.pressure.pressure_channels(), *self.gnss_word))
