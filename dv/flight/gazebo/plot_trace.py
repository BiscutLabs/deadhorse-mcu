"""Plot observed Gazebo roll and the measured actuator pulse widths."""
import json
import math
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main(folder):
    rows = [json.loads(line) for line in (folder / "trace.jsonl").read_bytes().splitlines()]
    if not rows:
        raise ValueError("No recorded frames")
    ts = [(r["before"]["sim_ns"] - rows[0]["before"]["sim_ns"]) / 1e9 for r in rows]
    if "transition" in rows[0]:
        fig, axes = plt.subplots(3, 1, figsize=(9, 6), sharex=True, constrained_layout=True)
        axes[0].plot(ts, [r["before"]["airspeed_m_s"] for r in rows])
        axes[0].set_ylabel("Airspeed (m/s)")
        for side, label in enumerate(("Left hinge", "Right hinge")):
            axes[1].plot(ts, [math.degrees(r["before"]["tilt_rad"][side]) for r in rows],
                         "-" if side == 0 else "--", label=label)
        axes[1].legend()
        axes[1].set_ylabel("Front tilt (deg)")
        axes[2].plot(ts, [r["before"]["wing_vertical_force_N"] for r in rows], label="Wing load")
        axes[2].axhline(2.5*9.80665, linestyle=":", color="#555555", label="Model weight")
        axes[2].legend()
        axes[2].set_ylabel("Upward force (N)")
        axes[-1].set_xlabel("Simulation time (s)")
        for ax in axes:
            ax.grid(True, alpha=.2)
        fig.suptitle("Stallion forward and back-transition • workstation pilot")
        fig.savefig(folder / "response.png", dpi=150)
        plt.close(fig)
        views = sorted(folder.glob("view-*/stallion.png"))
        if len(views) == 4:
            fig, panel = plt.subplots(2, 2, figsize=(12, 7), constrained_layout=True)
            for ax, view in zip(panel.flat, views, strict=True):
                index = int(view.parent.name.split("-")[1])
                row = rows[index]
                ax.imshow(plt.imread(view))
                ax.axis("off")
                measured = row["after"]
                tilt = math.degrees(sum(measured["tilt_rad"])/2)
                ax.set_title(f'{row["transition"]["stage"].capitalize()}   {ts[index]:.1f} s\n'
                             f'{measured["airspeed_m_s"]:.1f} m/s    ·    front tilt {tilt:.0f}°',
                             loc="left", fontsize=11)
            fig.savefig(folder / "flight-stages.png", dpi=135)
            plt.close(fig)
        return
    fig, axes = plt.subplots(4, 1, figsize=(9, 7), sharex=True, constrained_layout=True)
    axes[0].plot(ts, [r["before"]["roll_deg"] for r in rows], label="Odometry (deg)")
    axes[0].set_ylabel("Roll (deg)")
    axes[1].plot(ts, [math.degrees(r["before"]["gyro"][0]) for r in rows], label="Gazebo gyro")
    axes[1].plot(ts, [r["imu_counts"][3]/16.4 for r in rows], "--", label="Encoded gyro")
    axes[1].set_ylabel("Roll rate (deg/s)")
    names = ["Front left", "Front right", "Rear", "Tilt L", "Tilt R", "Aileron L", "Aileron R", "V-tail L", "V-tail R"]
    for ch, name in enumerate(names):
        axes[2 if ch < 3 else 3].plot(ts, [r["applied_pwm_us"][ch] for r in rows], label=name)
    axes[2].set_ylabel("Motor PWM (µs)")
    axes[3].set_ylabel("Servo PWM (µs)")
    for ax in axes:
        ax.grid(True, alpha=.2)
        ax.legend(loc="upper right", ncol=3, fontsize=8)
        for r, t in zip(rows, ts):
            if r["impulse_Nms"]:
                ax.axvline(t, color="#303030", alpha=.4, linewidth=.8)
    axes[-1].set_xlabel("Simulation time (s)")
    boundary = "observed controller outputs" if rows[0]["board"] else "scripted inputs"
    fig.suptitle("Stallion hover disturbance • " + boundary)
    fig.savefig(folder / "response.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
