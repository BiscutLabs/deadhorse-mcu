"""Replay the scripted bench altitude trial from UART1, PWM and native Gazebo evidence."""
import argparse
from bisect import bisect_left
import json
import math
from pathlib import Path
import statistics

import realtime_audit
from realtime_audit import rc_channels, require


PHASES = ("pad", "arm-low", "takeoff", "engage", "hold", "climb", "hold-after-climb",
          "descend", "hold-after-descend", "pressure-loss", "pressure-return", "disarm", "shutdown")
NS = 1_000_000_000
STEP = 2_000_000


def check_command(phase, channels):
    arm = phase not in ("pad", "disarm", "shutdown")
    request = phase in PHASES[3:11]
    vertical = {"climb": 1483, "descend": 500}.get(phase, 992)
    require(channels[4] == (1811 if arm else 172), f"{phase}: arm channel")
    require(channels[6] == vertical and all(channels[i] == 992 for i in (0, 1, 3)),
            f"{phase}: vertical or attitude stick")
    require(channels[5] == (992 if phase == "shutdown" else 1811 if request else 172),
            f"{phase}: hold request")
    require((channels[2] > 172) if phase in ("takeoff", "engage") else (channels[2] == 172),
            f"{phase}: throttle channel")


def pressure_payload(channels, stamp, raw, previous):
    """Decode the extension independently of the pilot and MCU encoders."""
    word = channels[8] + 2048 * channels[9]
    seq = channels[10]
    if stamp is None:
        require(previous is None and (channels[7], word, raw, seq) == (992, 0, 0, 0),
                "invalid pressure initialization")
        return None
    require(channels[7] == 0x5a5 and word == raw, "wrong UART1 pressure tag or data")
    if previous is not None:
        old_stamp, old_word, old_seq = previous
        require(stamp >= old_stamp and seq == (old_seq + (stamp != old_stamp)) % 2048
                and (stamp != old_stamp or word == old_word), "UART1 pressure sequence or value changed")
    return stamp, word, seq


def nearest(times, instant):
    i = bisect_left(times, instant)
    if i == 0 or i < len(times) and times[i] - instant < instant - times[i-1]:
        return i
    return i-1


def trajectory(times, zs, speeds, phase):
    def bounds(a, b):
        return bisect_left(times, a), bisect_left(times, b)

    i, j = bounds(phase["pad"], phase["arm-low"])
    pad = statistics.median(zs[i:j])
    engage = phase["engage"]
    reference = zs[nearest(times, engage)]
    a, b = bounds(engage+3*NS, engage+33*NS)
    errors = [abs(z-reference) for z in zs[a:b]]
    require(len(errors) == 15000 and phase["hold"] <= times[a] and times[b-1] < phase["climb"],
            "incomplete 30-second centered-stick hold")
    inside = sum(e <= .25 for e in errors)
    checks = dict(engage_at_three_metres=abs(reference-pad-3.) <= .25,
                  altitude_hold_30s=inside*100 >= 95*len(errors))
    metrics = dict(pad_world_z_m=pad, uart_engage_world_z_m=reference,
                   inside_quarter_m_samples=inside, hold_samples=len(errors),
                   hold_max_error_m=max(errors))
    for action, release, end, direction in (("climb","hold-after-climb","descend",1),
                                             ("descend","hold-after-descend","pressure-loss",-1)):
        start, stop = bounds(phase[action], phase[release])
        stable, finish = bounds(phase[release]+3*NS, phase[end])
        require(stop > start and finish-stable >= NS//STEP, f"{action}: missing maneuver or settled interval")
        displacement = (zs[stop]-zs[start])*direction
        peak_rate = max(abs(v) for v in speeds[start:finish])
        drift = max(abs(z-zs[stable]) for z in zs[stable:finish])
        retained = (zs[stable]-zs[start])*direction
        release_speed = statistics.median(speeds[max(start,stop-25):stop])
        checks[action+"_and_stick_release"] = (release_speed*direction > 0 and displacement > .5 and retained > .5 and
                                               peak_rate < 2 and drift <= .25)
        metrics[action] = dict(signed_travel_m=displacement, retained_travel_m=retained,
                               max_abs_vertical_m_s=peak_rate, release_50ms_median_speed_m_s=release_speed,
                               signed_stopping_distance_m=(zs[stable]-zs[stop])*direction,
                               settled_world_z_m=zs[stable], max_settled_drift_m=drift)
    return checks, metrics


def pin_cutoff(pwm, phases, last_fresh):
    engage, loss, restored, disarm = (phases[p] for p in ("engage","pressure-loss","pressure-return","disarm"))
    active = [(t,oe,valid) for t,oe,valid,_ in pwm if t >= engage]
    require(active and any(t <= loss for t,_,_ in active), "no hold PWM observations")
    times = [t for t,_,_ in active]
    require(times[0]-engage <= 8000 and all(0 < b-a <= 8000 for a,b in zip(times,times[1:])),
            "PWM pin observation gap")
    first_off = next((t for t,oe,_ in active if oe == 0), None)
    require(first_off is not None, "no all-nine-output cutoff")
    lag = first_off-last_fresh
    checks = dict(hold_all_nine_pins=all(oe == valid == 511 for t,oe,valid in active if t < first_off),
                  pressure_loss_cutoff=loss <= first_off < restored and 295000 <= lag <= 315000,
                  recovery_requires_rearm=all(oe == 0 for t,oe,_ in active if t >= first_off)
                  and any(restored <= t < disarm for t,_,_ in active) and times[-1] >= disarm)
    # Each motor idles at 1000 us; allow the common pin decoder's 1 us width tolerance per channel.
    motor_sums = [total for t,_,_,total in pwm if phases["hold"] <= t < phases["climb"]]
    require(motor_sums, "missing motor pin observations during zero-trigger hold")
    checks["zero_trigger_nonidle_motor_pwm"] = min(motor_sums) > 3*1001
    return checks, dict(last_fresh_uart_start_us=last_fresh, first_all_off_us=first_off, cutoff_us=lag,
                        zero_trigger_motor_frames=len(motor_sums), min_three_motor_sum_us=min(motor_sums))


def score(rows, epoch):
    times, zs, speeds, spi, pwm = [], [], [], [], []
    imu_time, pilot, phases, native = {}, {}, {}, {}
    latest = previous = previous_rc = last_fresh = loss_origin = None
    restored_samples = 0
    def us(raw):
        return (raw-epoch) & 0xffffffff

    for row in rows:
        kind = row["kind"]
        if kind == "plant":
            s = row["state"]
            t, z, v = s["sim_ns"], s["position"][2], s["linear_velocity"][2]
            require(math.isfinite(z) and math.isfinite(v) and (not times or t == times[-1]+STEP),
                    "missing or invalid plant truth")
            times.append(t)
            zs.append(z)
            speeds.append(v)
            imu_time[row["input_seq"]] = t
            stamp, pa = s["pressure_sim_ns"], s["pressure_pa"]
            if stamp is None:
                require(latest is None and pa is None and t-times[0] < 40_000_000, "missing native pressure")
            else:
                require(0 <= t-stamp < 40_000_000 and math.isfinite(pa) and pa > 0,
                        "native pressure stale or invalid")
                if latest is not None:
                    require((stamp,pa) == latest or stamp == latest[0]+20_000_000,
                            "native 50 Hz pressure missing or changed")
                latest = stamp, pa
                native[stamp] = pa
        elif kind == "spi":
            spi.append((us(row["start_us"]), imu_time.pop(row["seq"])))
        elif kind == "pilot":
            pilot[row["seq"]] = row, latest
        elif kind == "rc":
            sent, offered = pilot.pop(row["seq"])
            phase = sent["phase"]
            t = us(row["start_us"])
            require(previous_rc is None or 0 < t-previous_rc < 100000, "receiver gap reaches RC-loss deadline")
            previous_rc = t
            channels = rc_channels(bytes.fromhex(row["frame"]))
            if phase not in phases:
                require(len(phases) < len(PHASES) and phase == PHASES[len(phases)], f"unexpected phase {phase}")
                phases[phase] = t
            require(phase == next(reversed(phases)), f"phase regressed to {phase}")
            check_command(phase, channels)
            if phase == "shutdown":
                continue
            stamp, raw = sent["pressure_sim_ns"], sent["pressure_raw"]
            if phase == "pressure-loss":
                require(previous is not None and (stamp,raw) == previous[:2], "pressure changed during injected loss")
                if loss_origin is None:
                    loss_origin = last_fresh
            elif offered is None:
                require(stamp is None and phase == "pad", "native source missing on UART1")
            else:
                require((stamp,raw) == (offered[0],round(16*offered[1])), "UART1 pressure differs from native sample")
            current = pressure_payload(channels, stamp, raw, previous)
            if current != previous:
                last_fresh = t
                restored_samples += phase == "pressure-return"
            previous = current
        elif kind == "pwm":
            pwm.append((us(row["rise_us"]), row["oe_mask"], row["valid_mask"], sum(row["width_us"][:3])))
    require(tuple(phases) == PHASES and not pilot and restored_samples >= 2 and loss_origin is not None,
            "incomplete receiver scenario or missing restored pressure")
    require(spi and times and native, "missing SPI or native sensor evidence")
    spi_us = [t for t,_ in spi]
    require(all(a < b for a,b in zip(spi_us,spi_us[1:])) and spi_us[0] <= phases["arm-low"] and
            spi_us[-1] >= phases["disarm"], "SPI timestamps do not cover flight")
    phase_sim = {p:spi[nearest(spi_us,t)][1] for p,t in phases.items()}
    checks, metrics = trajectory(times,zs,speeds,phase_sim)
    # Standard-atmosphere oracle at each *measurement* timestamp, including while the radio is frozen.
    error = []
    for t,pa in native.items():
        if t < times[0]:
            continue
        i = bisect_left(times,t)
        require(i < len(times) and times[i] == t, "unmatched native pressure timestamp")
        ref = 101325*(1-.0065*zs[i]/288.15)**(9.80665/(287.05*.0065))
        error.append(abs(pa-ref))
    require(error and len(native)-len(error) <= 1, "no matched native pressure")
    checks.update(native_pressure_truth=max(error) < 2, uart1_pressure_and_controls=True)
    pin_checks, pins = pin_cutoff(pwm,phases,loss_origin)
    checks.update(pin_checks)
    metrics.update(pins=pins, native_pressure_max_error_pa=max(error), pressure_samples=len(error),
                   restored_pressure_samples=restored_samples, phase_uart_us=phases, phase_sim_ns=phase_sim,
                   reference="ENU z of nearest physically consumed SPI plant sample at first UART1 hold request")
    return checks, metrics


def audit(folder, meta):
    require(meta["source"] == "altitude-script", "expected a scripted altitude capture")
    result = realtime_audit.audit(folder, meta)
    with (folder/"events.jsonl").open() as rows:
        checks, metrics = score(map(json.loads, rows), meta["initial"]["time_us"])
    result["checks"].update(checks)
    result["altitude"] = metrics
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    folder = parser.parse_args().capture
    report = audit(folder, json.loads((folder/"result.json").read_bytes()))
    print(json.dumps(report, indent=2))
    raise SystemExit(not all(report["checks"].values()))
