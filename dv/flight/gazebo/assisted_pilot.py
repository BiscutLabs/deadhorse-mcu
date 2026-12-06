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

# CH3 is the same latched request produced by an Xbox Y press. No phase is
# selected by simulator truth or by the firmware's measured outputs.
VTOL = (
    ("pad", 1., DISARMED), ("arm", 1.2, ARMED),
    ("climb", 7., AssistedDemand(climb=.8, armed=True)),
    ("set-course", 2., AssistedDemand(yaw_left=.25, armed=True)), ("hover", 6., ARMED),
    ("request-forward", 17., AssistedDemand(armed=True, cruise_requested=True)),
    ("wing-right", 4., AssistedDemand(right=.8, armed=True, cruise_requested=True)),
    ("wing-hold-right", 3., AssistedDemand(armed=True, cruise_requested=True)),
    ("wing-left", 4., AssistedDemand(right=-.8, armed=True, cruise_requested=True)),
    ("wing-hold-left", 5., AssistedDemand(armed=True, cruise_requested=True)),
    ("request-hover", 32., ARMED),
)


def scripted(seconds, scenario=SCENARIO):
    end = 0.
    for label, duration, demand in scenario:
        end += duration
        if seconds < end:
            return label, demand
    return "disarm-final", DISARMED


class AssistedRadio:
    def __init__(self, gamepad=None, scenario=SCENARIO, vtol=False, extended_range=False):
        self.gamepad = gamepad
        self.scenario = scenario
        self.pressure = AltitudeRadio()
        self.gnss_stamp = None
        self.gnss_counter = 0
        self.vtol = vtol
        self.extended_range = extended_range
        self.wide = False
        self.scale = 0  # 0=0x5a5 (0.04m), 1=0x5a6 (1.0m), 2=0x5a7 (4.0m extended)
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
        x, y = state["gnss_east_m"], state["gnss_north_m"]
        vx, vy = state["gnss_east_m_s"], state["gnss_north_m_s"]
        if self.vtol and all(map(math.isfinite, (x, y, vx, vy))):
            # Only a fresh fix changes the scale. Hysteresis keeps the
            # pressure marker and all four retained GNSS words consistent.
            distance, speed = max(abs(x),abs(y)), max(abs(vx),abs(vy))
            if self.extended_range and (distance > 900 or speed > 24):
                self.scale = 2
            elif self.scale == 2 and (distance >= 800 or speed >= 20):
                self.scale = 2
            elif distance > 35 or speed > 5:
                self.scale = 1
            elif distance < 30 and speed < 4:
                self.scale = 0
            else:
                self.scale = 1 if self.scale >= 1 else 0
            self.wide = self.scale >= 1
        step_m, step_m_s = ((.04, .01), (1., .025), (4., .05))[self.scale]
        scaled = (x/step_m, y/step_m, vx/step_m_s, vy/step_m_s)
        # Endpoints are reserved. Never turn an out-of-range fix into a stationary edge.
        if (not all(math.isfinite(v) and 0 < round(v)+1024 < 2047 for v in scaled)
                or (self.scale >= 1 and any(abs(round(v)) > 1000 for v in scaled[:2]))):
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
        tag,*pressure = self.pressure.pressure_channels()
        if self.scale == 2 and tag == 0x5a5:
            tag = 0x5a7
        elif self.scale == 1 and tag == 0x5a5:
            tag = 0x5a6
        return AltitudeFrame((*channels[:7],tag,*pressure,*self.gnss_word))
