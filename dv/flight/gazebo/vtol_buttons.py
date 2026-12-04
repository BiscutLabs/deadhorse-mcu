"""Run the pilot's rejected low-altitude Y press, then two eligible presses."""
from dataclasses import replace
from itertools import groupby

from assisted_pilot import VTOL
import realtime_audit as common
import vtol_audit


def button_scenario():
    parity = False
    for phase, seconds, demand in VTOL:
        if phase == "climb":
            yield "takeoff", 2.4, replace(demand, y_button_level=parity)
            seconds -= 2.4
        if phase in ("climb", "request-forward", "request-hover"):
            parity = not parity
        yield phase, seconds, replace(demand, y_button_level=parity)


def audit(folder, meta):
    result = common.audit(folder, meta)
    radio, times, pins = vtol_audit.physical_pins(folder, meta)
    armed = [c for c in radio if c[4] > 1400]
    common.require(all(c[5] == 1760 for c in armed), "missing Xbox button stream")
    groups = [(level, len(list(frames))) for level, frames in groupby(armed, key=lambda c: c[2])]
    common.require([level for level, _ in groups] == [172, 1811, 172, 1811],
                   "expected exactly three physical Y edges after arming")
    # Score the intended mode of each press independently from the firmware.
    # The first, below the entry floor, must leave the aircraft in hover.
    intended = []
    previous = 172
    edges = 0
    for c in radio:
        if c[4] > 1400 and c[2] != previous:
            previous = c[2]
            edges += 1
        frame = list(c)
        frame[2] = 1811 if edges == 2 and c[4] > 1400 else 172
        intended.append(frame)
    raw = vtol_audit.physical_samples(folder, radio, times, pins)
    first = next(s for s in raw if s.armed and s.request)
    early = [first]
    for s in raw:
        if not s.request:
            break
        early.append(s)
    checks, metrics = vtol_audit.score(vtol_audit.physical_samples(folder, intended, times, pins),
                                       steering=True)
    checks.update(low_press_below_entry_floor=first.z < 3,
                  held_rejected_press_stays_in_hover=max(s.z for s in early)>3 and
                  # Hover yaw can tilt one pod. Forward conversion tilts both.
                  all(s.live and min(s.tilt)<5 and s.pulses[2]>1000 for s in early),
                  continuous_rear_stop_at_pins=vtol_audit.rear_pin_sequence(intended, times, pins),
                  continuous_physical_imu=result["spi_interburst_us"]["maximum"] < 6000)
    metrics.update(rejected_press_height_m=first.z, wire_level_groups=groups)
    result["checks"].update(checks)
    result["vtol"] = metrics
    return result
