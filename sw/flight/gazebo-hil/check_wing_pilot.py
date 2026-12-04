"""Check wing-pilot control causality with paired external sensor/receiver histories."""
import argparse
import json
from pathlib import Path
from statistics import median

from check_altitude import ROOT, image_digests, rc_frame
from check_vtol import Encounter


def drive(trial, seconds, *, right=0., forward=0., trigger=0., **sensors):
    span = trial.hold(seconds, request=True, speed=22., **sensors)
    for i in range(span.start, span.stop):
        axes, raw = trial.rows[i].rsplit(" ", 1)
        if raw == "-":
            continue
        word = int.from_bytes(bytes.fromhex(raw)[3:25], "little")
        channels = [(word >> (11*j)) & 2047 for j in range(16)]
        channels[0] = round(992 + 819*right)
        channels[1] = round(992 + 819*forward)
        channels[6] = round(992 + 819*trigger)
        frame = rc_frame(True, 0, True, 0, 0, 0, enumerate(channels))
        trial.rows[i] = axes + " " + frame
    return span


def airborne():
    trial = Encounter()
    trial.east = -350.
    trial.hold(.3, armed=False)
    trial.hold(.4)
    trial.hold(6., climb=.8, to_height=4.6)
    trial.hold(1.5)
    trial.hold(.3, request=True)
    # Finish the 0->22 m/s cruise schedule and settle the drag trim before
    # comparing pitch releases against a flight with no stick deflection.
    drive(trial, 25.)
    return trial


def witness(exe, right=0., forward=0., trigger=0.):
    trial = airborne()
    test = drive(trial, 1., right=right, forward=forward, trigger=trigger)
    neutral = drive(trial, 1.5)
    pins = trial.play(exe)
    during = pins[test][-100:]
    after = pins[neutral][-100:]
    if not all(p[2:5] == [1000,2000,1000] for p in during+after):
        raise ValueError("pilot trial did not remain on both tilted front rotors with aft stopped")
    return [median(p[k] for p in during) for k in range(9)], after[-1]


def translated_pressure(exe, height):
    trial = airborne()
    # Carry the airframe upward with center sticks. Once all motion ends the
    # two absolute pressure readings differ by 2 m, but the forces, attitude,
    # speed and velocity are identical. A stored height would bias elevator.
    drive(trial, 4., to_height=height)
    settled = drive(trial, 17.)
    pins = trial.play(exe)[settled][-100:]
    if not all(p[2:5] == [1000,2000,1000] for p in pins):
        raise ValueError("steady pressure translation unexpectedly aborted wing flight")
    return median(p[7] for p in pins)


def range_guard(exe, height, seconds, forward):
    trial = airborne()
    span = drive(trial, seconds, forward=forward, to_height=height)
    returned = trial.play(exe)[span]
    if not any(p[2]==1000 for p in returned[:100]) or not all(p[2]>1000 for p in returned[-100:]):
        raise ValueError(f"manual pitch failed to restore aft thrust near the pressure limit at {height} m")
    return next(i*.002 for i,p in enumerate(returned) if p[2]>1000)


def check(exe):
    neutral, final = witness(exe)
    pull, release_pull = witness(exe, forward=-.5)
    push, release_push = witness(exe, forward=.5)
    left, _ = witness(exe, right=-.8)
    right, _ = witness(exe, right=.8)
    climb, _ = witness(exe, trigger=.8)
    if not pull[7]+35 < neutral[7] < push[7]-35:
        raise ValueError(f"incorrect elevator response to pull/neutral/push: {pull[7],neutral[7],push[7]}")
    if left[5]-left[6] >= -20 or right[5]-right[6] <= 20:
        raise ValueError("opposed aileron response missing")
    if climb != neutral:
        raise ValueError("hover climb input changed established wing output")
    if release_pull != final or release_push != final:
        raise ValueError("neutral controls failed to return to level trim for identical external state")
    pressure_pair = [translated_pressure(exe,z) for z in (4.6,6.6)]
    if abs(pressure_pair[0]-pressure_pair[1])>2:
        raise ValueError(f"neutral elevator retained prior absolute altitude: {pressure_pair}")
    return dict(elevator_us=[pull[7],neutral[7],push[7]],
                aileron_difference_us=[left[5]-left[6],right[5]-right[6]],
                settled_elevator_at_two_heights_us=pressure_pair,
                lower_return_s=range_guard(exe,1.3,4.,.5),
                upper_return_s=range_guard(exe,19.2,10.,-.5))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    args.output.resolve().relative_to(ROOT/"build")
    args.output.mkdir(exist_ok=False,parents=True)
    result = image_digests(args.firmware)
    try:
        result.update(check(args.firmware.resolve()/"rt-sil"),status="passed")
        print(json.dumps(result))
    except ValueError as error:
        result.update(status="failed",error=str(error))
        raise
    finally:
        (args.output/"result.json").write_text(json.dumps(result,indent=2)+"\n")
