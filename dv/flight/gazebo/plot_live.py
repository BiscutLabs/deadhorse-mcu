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
                pilot.append((t, *event["channels"][:5]))
            elif kind == "pwm" and (not pins or t - pins[-1][0] >= .015):
                on = event["valid_mask"] == event["oe_mask"] == 511
                pins.append((t, *(event["width_us"][:3] if on else (math.nan,)*3)))
            elif kind == "plant" and (not samples or t - samples[-1][0] >= .015):
                s = event["state"]
                w,x,y,z = s["quaternion_wxyz"]
                pitch = math.degrees(math.asin(max(-1, min(1, 2*(w*y-z*x)))))
                samples.append((t, s["position"][2], s["roll_deg"], pitch))
    fig, ax = plt.subplots(4, 1, figsize=(10, 8), sharex=True, constrained_layout=True)
    for axis, rows, labels, unit in (
        (ax[0], pilot, ("Roll", "Pitch", "Collective", "Yaw", "Arm"), "CRSF ticks"),
        (ax[1], pins, ("Front left", "Front right", "Rear"), "Pulse width (µs)"),
        (ax[2], [(t,r,p) for t,_,r,p in samples], ("Roll", "Pitch"), "Attitude (°)"),
        (ax[3], [(t,h) for t,h,_,_ in samples], ("Height",), "Height (m)"),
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
