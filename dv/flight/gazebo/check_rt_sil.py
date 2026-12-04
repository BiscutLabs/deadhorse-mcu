"""Build the native RT500 Gazebo peer and check its CRSF-to-actuator behavior."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median
import subprocess

from receiver import Pilot

ROOT = Path(__file__).resolve().parents[3]


def check(exe):
    samples = []
    axes = "0 0 2048 0 0 0"

    def send(*, pilot=None, imu=axes, bad_crc=False):
        data = pilot.frame() if pilot else b""
        if bad_crc:
            data = data[:-1] + bytes([data[-1] ^ 1])
        samples.append(f"{imu} {data.hex() or '-'}")
        return len(samples) - 1

    low, high, trim = Pilot(), Pilot(armed=True), Pilot(armed=True, throttle=.5)
    cold_high = send(pilot=high)
    send(pilot=low)
    corrupt = send(pilot=high, bad_crc=True)
    idle = send(pilot=high)
    send(pilot=trim)
    for _ in range(4):
        hover = send()
    for _ in range(5):
        roll = send(pilot=Pilot(armed=True, throttle=.5, roll=.3))
    for _ in range(5):
        measured_roll = send(pilot=trim, imu="0 0 2048 700 0 0")
    for _ in range(3):
        stale_imu = send(imu="no-imu")
    no_rearm = send(pilot=trim)
    send(pilot=low)
    send(pilot=high)
    send(pilot=trim)
    for _ in range(50):
        stale_rc = send()
    send(pilot=low)
    send(pilot=high)
    disarm = send(pilot=low)
    process = subprocess.run([exe], text=True, capture_output=True, check=True,
                             input="\r\n".join([*samples, "quit", ""]))
    rows = process.stdout.splitlines()
    if len(rows) != 1+len(samples) or rows[0] != "READY":
        raise ValueError("native handshake or output count")
    widths = []
    for index, row in enumerate(rows[1:]):
        fields = row.split()
        if fields[:2] != ["PWM", str(index)] or len(fields) != 11:
            raise ValueError(f"malformed output: {row}")
        widths.append(list(map(int, fields[2:])))
    for index in [cold_high, corrupt, stale_imu, no_rearm, stale_rc, disarm]:
        if widths[index] != [0]*9:
            raise ValueError(f"outputs enabled at tick {index}: {widths[index]}")
    if widths[idle] != [1000,1000,1000,1000,2000,1500,1500,1500,1500]:
        raise ValueError(f"armed idle {widths[idle]}")
    if widths[hover] != [1350,1350,1280,1000,2000,1500,1500,1500,1500]:
        raise ValueError(f"hover trim {widths[hover]}")
    if widths[roll][0] <= widths[roll][1] or widths[measured_roll][0] >= widths[measured_roll][1]:
        raise ValueError(f"pilot or gyro roll direction {widths[roll]} {widths[measured_roll]}")
    return dict(steps=len(samples), trim=widths[hover], positive_roll=widths[roll],
                gyro_feedback=widths[measured_roll], disabled_at=[cold_high, corrupt, stale_imu,
                                                                no_rearm, stale_rc, disarm])


def check_yaw_reversal(exe):
    """Isolated hover yaw inertia with actuator travel and 20 ms gyro latency."""
    rate = 0.
    history = [0.] * 10
    hinges = [0., 0.]
    scored = [[], []]
    with subprocess.Popen([exe], text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as peer:
        try:
            if peer.stdout.readline().strip() != "READY":
                raise ValueError("yaw fixture handshake")
            for tick in range(600):
                # Allow trim to settle, then use the same half-second stick reversals as Gazebo.
                phase = (tick-100)//250
                yaw = (0., .12, -.12)[phase+1]
                rc = Pilot(throttle=.5 if tick >= 10 else 0., yaw=yaw, armed=tick>0)
                gyro = round(history.pop(0) * 16.4*180/math.pi)
                peer.stdin.write(f"0 0 2048 0 0 {gyro} {rc.frame().hex() if tick%10==0 or tick==1 else '-'}\n")
                peer.stdin.flush()
                fields = peer.stdout.readline().split()
                if fields[:2] != ["PWM", str(tick)] or len(fields) != 11:
                    raise ValueError(f"yaw fixture PWM at tick {tick}")
                widths = list(map(int, fields[2:]))
                if any(widths):
                    for side, travel in enumerate((widths[3]-1000, 2000-widths[4])):
                        angle = travel * math.pi / 2000
                        hinges[side] += max(-.004, min(.004, angle-hinges[side]))
                    thrust_x = [25 * (widths[i]-1000)/1000 * math.sin(hinges[i]) for i in range(2)]
                    rate += .002 * .34 * (thrust_x[1] - thrust_x[0])/.32
                history.append(rate)
                if phase >= 0 and .04 < ((tick-100)%250)*.002 < .35:
                    scored[phase].append(rate)
        finally:
            peer.stdin.close()
        if peer.wait() != 0:
            raise ValueError("yaw fixture peer exited with an error")
    positive, negative = map(median, scored)
    if positive <= .003 or negative >= -.003:
        raise ValueError(f"yaw rate did not reverse: {positive:.5f}, {negative:.5f} rad/s")
    return [positive, negative]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.relative_to(ROOT/"build")
    out.mkdir(parents=True, exist_ok=False)
    app = args.firmware.resolve()/"board-app"
    ctl = ROOT/"sw/flight/loop-measurement/src"
    includes = [ctl, ROOT/"sw/hal", app, *[app/name for name in
                ("soc-map", "dma", "timers", "spi_host", "pinmux", "uart")]]
    exe = out/"rt-sil"
    subprocess.run(["gcc", "-Os", "-DGAZEBO_REALTIME", "-DGAZEBO_NATIVE_RT", "-Wall", "-Wextra",
                    "-Werror", *["-I"+str(p) for p in includes], ROOT/"sw/flight/gazebo-hil/hil.c",
                    ctl/"control_step.c", ctl/"control_init.c", "-o", exe], check=True)
    result = check(exe)
    result["yaw_reversal_medians_rad_s"] = check_yaw_reversal(exe)
    result.update(status="passed", native_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
                  real_flash_sha256=hashlib.sha256((app/"slot-a.flash").read_bytes()).hexdigest())
    (out/"result.json").write_text(json.dumps(result, indent=2)+"\n")
    print(f"PASS native RT500 steps={result['steps']} trim={result['trim']} executable={exe}")


if __name__ == "__main__":
    main()
