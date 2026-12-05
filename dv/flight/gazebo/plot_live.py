"""Plot recorded pilot channels, measured motor pulses and Gazebo motion in PC time."""
import json
import math
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def plot(folder):
    start = None
    assisted = False
    samples, pilot, pins = [], [], []
    with (folder / "events.jsonl").open() as source:
        for line in source:
            event = json.loads(line)
            kind = event["kind"]
            if kind == "go":
                start = event["host_ns"]
            if start is None:
                continue
            t = (event["host_ns"] - start) / 1e9
            if kind == "pilot":
                assisted |= "gnss_word" in event
                pilot.append((t, *event["channels"][:7]))
            elif kind == "pwm" and (not pins or t - pins[-1][0] >= .015):
                on = event["valid_mask"] == event["oe_mask"] == 511
                pins.append((t, *(event["width_us"][:3] if on else (math.nan,)*3)))
            elif kind == "plant" and (not samples or t - samples[-1][0] >= .015):
                s = event["state"]
                w,x,y,z = s["quaternion_wxyz"]
                pitch = math.degrees(math.asin(max(-1, min(1, 2*(w*y-z*x)))))
                yaw = math.degrees(math.atan2(2*(w*z+x*y), 1-2*(y*y+z*z)))
                samples.append((t, *s["position"], s["roll_deg"], pitch, yaw))
    fig, ax = plt.subplots(4, 1, figsize=(10, 8), sharex=True, constrained_layout=True)
    if assisted:
        commands = [(t,right,forward,climb,yaw,arm) for t,right,forward,_,yaw,arm,_,climb in pilot]
        labels = ("Right", "Forward", "Climb", "Left yaw", "Arm")
        if any(sample[3] > 1400 for sample in pilot):
            commands = [(*cmd, sample[3]) for cmd,sample in zip(commands,pilot)]
            label = "Y button edge" if any(sample[6] in (1680, 1760) for sample in pilot) else "Forward-flight request"
            labels = ("Stick right", "Stick forward", "Trigger demand", "Left yaw", "Arm", label)
        attitude = [(t,yaw) for t,_,_,_,_,_,yaw in samples], ("Heading",)
        position = [s[:4] for s in samples], ("East", "North", "Height")
    else:
        commands, labels = [s[:6] for s in pilot], ("Roll", "Pitch", "Collective", "Yaw", "Arm")
        attitude = [(s[0],s[4],s[5]) for s in samples], ("Roll", "Pitch")
        position = [(s[0],s[3]) for s in samples], ("Height",)
    for axis, rows, labels, unit in (
        (ax[0], commands, labels, "CRSF ticks"),
        (ax[1], pins, ("Front left", "Front right", "Rear"), "Pulse width (µs)"),
        (ax[2], *attitude, "Angle (°)"),
        (ax[3], *position, "Position (m)"),
    ):
        if rows:
            times, *series = zip(*rows)
            for values, label in zip(series, labels):
                axis.plot(times, values, linewidth=1.2, label=label)
            axis.legend(ncol=len(labels), loc="upper right", fontsize=8)
        axis.grid(alpha=.22)
        axis.set_ylabel(unit)
    ax[-1].set_xlabel("Seconds since FPGA stream start")
    fig.suptitle("Stallion • Receiver input, motor pulses and Gazebo response", x=.065, ha="left")
    fig.savefig(folder / "response.png", dpi=140)
    plt.close(fig)


if __name__ == "__main__":
    plot(Path(sys.argv[1]))
