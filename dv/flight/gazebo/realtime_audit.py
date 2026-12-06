"""Reconcile the recorded USB bytes, actual SPI/UART/PWM pins and live Gazebo trajectory."""
from collections import Counter, deque
from array import array
import hashlib
import json
import math
from pathlib import Path
import statistics
import struct

from stream_link import observation, RAW_HEADER
import stream_wire as wire
from xbox_audit import XboxOutputs, XboxReports


def require(condition, message):
    if not condition:
        raise ValueError(message)


def packets(path, direction, session, *, acquire_session=False):
    decoder = wire.StreamDecoder(session if acquire_session else None)
    previous = 0
    with path.open("rb") as data:
        while header := data.read(RAW_HEADER.size):
            kind, stamp, size = RAW_HEADER.unpack(header)
            body = data.read(size)
            require(kind in (b"R", b"W") and len(body) == size and stamp >= previous,
                    "invalid raw J13 record")
            previous = stamp
            if kind == direction:
                for packet in decoder.feed(body):
                    if packet["session"] == session:
                        yield stamp, packet
    require(not decoder.buffer, "incomplete final J13 packet")


def rc_channels(raw):
    require(len(raw) == 26 and raw[:3] == bytes.fromhex("c81816"), "invalid RC frame header")
    # Polynomial long division of the full received codeword (type, payload, CRC).
    remainder = int.from_bytes(raw[2:], "big")
    while remainder.bit_length() > 8:
        remainder ^= 0x1d5 << (remainder.bit_length() - 9)
    require(remainder == 0, "receiver waveform CRC")
    bits = int.from_bytes(raw[3:-1], "little")
    return [(bits >> (11*i)) & 2047 for i in range(16)]


def latency_ms(samples):
    values = sorted(samples)
    if not values:
        return None
    return dict(median=statistics.median(values), p99=values[math.ceil(.99*len(values))-1], maximum=values[-1])


def controller_pressure(state, previous, row):
    """Reconstruct CH8–11 from the native state at this radio poll and prior on-wire token."""
    stamp, word, seq = previous
    observed = state["pressure_sim_ns"]
    if observed is not None:
        age = state["sim_ns"] - observed
        require(age >= 0, "controller pressure is from the future")
        if observed == stamp:
            require(round(16 * state["pressure_pa"]) == word, "native pressure changed at the same timestamp")
        if age < 40_000_000 and observed != stamp:
            require(stamp is None or observed > stamp, "controller pressure clock went backwards")
            stamp, word, seq = observed, round(16 * state["pressure_pa"]), (seq+1) % 2048
    require((row["pressure_sim_ns"], row["pressure_raw"]) == (stamp, word),
            "controller pressure differs from the most recent eligible native sample")
    return (stamp, word, seq), [992 if stamp is None else 0x5a5, word%2048, word//2048, seq]


GNSS_EMPTY = (1024, 1024, 1024, 1024, 0)
GNSS_FIELDS = ("gnss_east_m","gnss_north_m","gnss_east_m_s","gnss_north_m_s")


def wide_fix_format(state, previous_stamp, wide, extended=False):
    scale = int(wide) if not isinstance(wide, bool) else (1 if wide else 0)
    stamp = state["gnss_sim_ns"]
    if stamp is None or stamp == previous_stamp or state["sim_ns"]-stamp >= 150_000_000:
        return scale if extended else bool(scale)
    values = [state[k] for k in GNSS_FIELDS]
    if not all(map(math.isfinite, values)):
        return scale if extended else bool(scale)
    pos = max(abs(v) for v in values[:2])
    speed = max(abs(v) for v in values[2:])
    if extended and (pos > 900 or speed > 24 or (scale == 2 and (pos >= 800 or speed >= 20))):
        return 2
    next_wide = pos > 35 or speed > 5 or (scale >= 1 and (pos >= 30 or speed >= 4))
    return (1 if next_wide else 0) if extended else next_wide


def receiver_gnss(state, previous, row, wide=False):
    """Reconstruct each fix, including retained, invalid and sequence-wrap cases."""
    scale = int(wide) if not isinstance(wide, bool) else (1 if wide else 0)
    stamp, word, seq = previous
    observed = state["gnss_sim_ns"]
    if observed is not None:
        age = state["sim_ns"]-observed
        require(age >= 0 and (stamp is None or observed >= stamp), "GNSS timestamp is future or regressed")
        if age < 150_000_000:
            values = [state[key] for key in GNSS_FIELDS]
            lsbs = ((.04,.04,.01,.01), (1.,1.,.025,.025), (4.,4.,.05,.05))[scale]
            codes = [1024+round(v/lsb) if math.isfinite(v) else -1
                     for v,lsb in zip(values, lsbs)]
            valid = all(0 < c < 2047 for c in codes) and (scale == 0 or all(24<=c<=2024 for c in codes[:2]))
            if observed != stamp and valid:
                seq = seq % 2047 + 1
            expected = tuple([*codes,seq]) if valid else GNSS_EMPTY
            require(observed != stamp or expected == word, "GNSS fields changed at retained epoch")
            stamp,word = observed,expected
    require((row["gnss_sim_ns"],row["gnss_word"]) == (stamp,list(word)),
            "pilot GNSS differs from the native fix or sequence")
    return (stamp,word,seq),list(word)


def check_loader_evidence(folder, meta):
    proof_path,raw_path = folder/"loader.json",folder/"loader.wire"
    if "loader" not in meta:
        require(not proof_path.exists() and not raw_path.exists(),"unbound loader evidence")
        return
    proof = meta["loader"]
    require(json.loads(proof_path.read_bytes())==proof,"loader receipt differs from the session record")
    with raw_path.open("rb") as data:
        require(hashlib.file_digest(data,"sha256").hexdigest()==proof["wire_sha256"],"loader wire checksum changed")
    require(proof["wire_replayed"] is True and proof["cold_boot"] is True and
            proof["fixture_profile"]=="gazebo-reloadable-bmi270-crsf-pwm9" and
            1<=proof["session"]<=65535 and meta["session"]==proof["session"]%65535+1,
            "loader evidence does not bind this flight session to a verified cold boot")
    if "qualification" in meta:
        require(meta["qualification"]["fixture_id"]==proof["fixture_id"],
                "programmed design differs from runtime loader identity")


def audit(folder, meta):
    check_loader_evidence(folder,meta)
    for filename in ("events.jsonl", "uart.wire"):
        if filename + "_sha256" in meta:
            with (folder / filename).open("rb") as data:
                require(hashlib.file_digest(data, "sha256").hexdigest() == meta[filename + "_sha256"],
                        f"{filename} checksum changed")
    path = folder / "uart.wire"
    session = meta["session"]
    sent = ((stamp, msg) for stamp, msg in packets(path, b"W", session)
            if msg["kind"] in (wire.IMU, wire.PILOT))
    controls = ((stamp,msg) for stamp,msg in packets(path,b"W",session)
                if msg["kind"] in (wire.START,wire.GO,wire.STOP,wire.STATUS))
    received = packets(path, b"R", session)
    axes_by_seq, radio_by_seq, pwm_by_seq = {}, {}, {}
    counts = Counter()
    latency = {k: array("f") for k in ("sensor_send_to_spi_observation", "pilot_send_to_uart_observation",
                                       "pwm_forward_to_first_physics_echo")}
    checks = {}
    first = last = None
    max_age = max_span = max_alt = 0
    first_active_s = cutoff_s = None
    disabled_after_reconnect = True
    from pilot_motion import PilotMotion
    motion = PilotMotion()
    first_z = 0
    previous_source = previous_pwm = previous_spi = previous_radio = None
    first_spi_us = previous_spi_us = previous_span = None
    spi_intervals = array("I")
    boundary = {}
    last_applied = 0
    go = None
    go_ack = False
    last_rc_before_loss = cutoff_board_us = None
    source = meta["source"]
    pressure_state, prior_pressure = None, (None, 0, 0)
    vtol = source in ("vtol-script","vtol-buttons","vtol-airplane","vtol-yaw-release","xbox-vtol") or meta.get("vtol_hover_regression",False)
    extended = bool(meta.get("extended_gnss_range", False))
    wide = 0 if extended else False
    assisted = vtol or source in ("assisted-script","xbox-assisted","assisted-incident","assisted-ringdown","assisted-reversals")
    prior_gnss = (None, GNSS_EMPTY, 0)
    require(assisted or source in ("xbox","xbox-replay","scripted-crsf","altitude-script","xbox-altitude"), "unrecognized pilot source")
    xbox = XboxReports("xbox" if source == "xbox-altitude" else source,
                       meta.get("y_button_events", False),
                       meta.get("bumper_yaw", False),
                       meta.get("vtol_acro", False)) if source in ("xbox","xbox-replay","xbox-altitude","xbox-assisted","xbox-vtol") else None
    outputs = XboxOutputs(meta["initial"]["time_us"]) if xbox else None
    active_stick_seen = False
    recent_ages = deque(maxlen=500)
    phase_counts = Counter()
    commanded_ppm = {0}
    phase_depths = deque(maxlen=3)
    previous_trim = 0
    periodic_reports = 0
    previous_deadline = None
    pace_ref=None
    clock_profile=meta.get("wall_pacing")
    require(clock_profile in (None,"fifo10-v1","fifo14-v1"),"unknown simulator pacing profile")
    fifo_target=10 if clock_profile=="fifo10-v1" else 14
    reserve=meta.get("sensor_playout_ns")
    if source in ("assisted-incident","assisted-ringdown","assisted-reversals"):
        require(reserve==32_000_000 and clock_profile=="fifo14-v1","missing qualified sensor playout profile")
    if reserve is not None:
        require(reserve==32_000_000,"unrecognized sensor playout reserve")
    playout_origin=None
    playout_late_ns=0
    min_arrival_headroom=None
    with (folder / "events.jsonl").open() as rows:
        for line in rows:
            row = json.loads(line)
            kind = row["kind"]
            counts[kind] += 1
            if kind == "go":
                go = row["host_ns"]
                continue
            if kind == "sim_reset":
                continue
            if kind == "gamepad":
                require(xbox is not None, "unexpected gamepad journal for scripted pilot")
                xbox.poll(row)
                continue
            if kind in ("plant", "pilot"):
                stamp, packet = next(sent)
                seq = packet["seq"]
                require(stamp == row["host_ns"], "J13 write timestamp differs from journal")
                if kind == "pilot":
                    frame = packet["payload"]
                    require(packet["kind"] == wire.PILOT and seq == row["seq"] and
                            frame.hex() == row["frame"] and rc_channels(frame) == row["channels"],
                            "pilot demand differs from the transmitted channels")
                    extension = gnss = None
                    if (source == "xbox-altitude" or assisted) and row["phase"] != "shutdown":
                        prior_pressure, extension = controller_pressure(pressure_state, prior_pressure, row)
                        if assisted:
                            if vtol:
                                wide = wide_fix_format(pressure_state,prior_gnss[0],wide,extended=extended)
                                scale_now = int(wide) if not isinstance(wide, bool) else (1 if wide else 0)
                                if scale_now == 2 and prior_pressure[0] is not None:
                                    extension[0] = 0x5a7
                                elif scale_now == 1 and prior_pressure[0] is not None:
                                    extension[0] = 0x5a6
                            prior_gnss,gnss = receiver_gnss(pressure_state,prior_gnss,row,wide)
                            require(row["channels"][7:] == extension+gnss, "assisted sensor fields differ on UART")
                    if xbox:
                        xbox.sent(seq,row["channels"],row["phase"],stamp,pressure=extension,gnss=gnss)
                    if xbox and row["phase"] != "shutdown":
                        counts["controller_frames"] += 1
                        c = row["channels"]
                        active_stick_seen |= c[4] > 1400 and (
                            c[2] > 400 or any(abs(c[i] - 992) > 50 for i in (0, 1, 3))
                            or assisted and abs(c[6]-992) > 50)
                    radio_by_seq[seq] = (frame, row["phase"], stamp)
                    continue
                s = row["state"]
                if reserve is not None:
                    if playout_origin is None:
                        playout_origin=s["deadline_ns"],s["arrival_ns"]
                    native,host=playout_origin
                    due=host+reserve+s["deadline_ns"]-native
                    require((row["playout_origin_deadline_ns"],row["playout_origin_host_ns"],row["playout_due_ns"])
                            ==(native,host,due) and stamp>=max(due,s["arrival_ns"]),
                            "physical sensor offer predates its source or immutable playout schedule")
                    playout_late_ns=max(playout_late_ns,stamp-due)
                    headroom=due-s["arrival_ns"]
                    min_arrival_headroom=headroom if min_arrival_headroom is None else min(headroom,min_arrival_headroom)
                else:
                    require("playout_due_ns" not in row,"sensor reserve missing from capture metadata")
                if source == "xbox-altitude" or assisted:
                    pressure_state = s
                tick, causal, *axes = struct.unpack("<II6h", packet["payload"])
                raw = [round(x * 2048/9.80665) for x in s["accel"]]
                raw += [round(x * (180/math.pi) * 16.4) for x in s["gyro"]]
                require(packet["kind"] == wire.IMU and seq == row["input_seq"] and
                        tick == s["seq"] and s["sim_ns"]==s["seq"]*2_000_000 and
                        causal == s["applied_pwm_seq"] and
                        axes == row["axes"] == [max(-32768, min(32767, n)) for n in raw],
                        "Gazebo and external sensor packet differ")
                require(previous_source is None or tick == previous_source + 1, "Gazebo skipped a sample")
                previous_source = tick
                if previous_deadline is not None:
                    interval = s["deadline_ns"] - previous_deadline
                    require(interval%2==0 and abs(interval-2_000_000)<=4000,
                            "native raw wall period outside the 2000 ppm range")
                    actual = (2_000_000-interval)//2
                    require(actual in commanded_ppm, "native wall rate was never requested")
                    if pace_ref is not None and pace_ref+110_000_000<s["deadline_ns"]<pace_ref+2_000_000_000:
                        require(actual==previous_trim,"native wall rate did not settle to the physical FIFO correction")
                    phase_counts[actual]+=1
                previous_deadline = s["deadline_ns"]
                axes_by_seq[seq] = (axes, stamp)
                if causal:
                    require(causal in pwm_by_seq and s["pwm_us"] == pwm_by_seq[causal] and
                            bool(s["output_enabled"]) == any(s["pwm_us"]), "unobserved actuator input to Gazebo")
                    counts["plant_echo"] += 1
                    if causal != last_applied:
                        require(causal > last_applied and s["arrival_ns"] >= s["pwm_host_ns"],
                                "actuator sequence or physics echo time regressed")
                        latency["pwm_forward_to_first_physics_echo"].append((s["arrival_ns"]-s["pwm_host_ns"])/1e6)
                        last_applied = causal
                else:
                    require(not any(s["pwm_us"]), "uncaptured rotor command")
                    if row["flight_s"] > .2:
                        counts["plant_stale"] += 1
                if first is None:
                    first = s
                    first_z = s["position"][2]
                last = s
                max_alt = max(max_alt, s["position"][2] - first_z)
                age = (s["arrival_ns"] - first["arrival_ns"]) - (s["deadline_ns"] - first["deadline_ns"])
                recent_ages.append(age)
                max_age = max(max_age, age)
                t = row["flight_s"]
                motion.observe(t, s)
                continue
            stamp, packet = next(received)
            pins = observation(packet)
            normalized = json.loads(json.dumps(pins))
            require(stamp == row["host_ns"] and all(row[k] == v for k, v in normalized.items()),
                    "raw J13 response and observed pins differ")
            n = row["seq"]
            if kind == "status":
                request_ns,request=next(controls)
                command={1:wire.START,2:wire.GO,3:wire.STOP}.get(n,wire.STATUS)
                require(request["kind"]==command and request["seq"]==n and request_ns<=stamp and
                        row["capabilities"]==7 and row["rate"]==500,
                        "status response differs from fixture command, rate or capabilities")
                if n in (1,2,3):
                    require(n not in boundary and tuple(boundary)==tuple(range(1,n)),
                            "fixture START/GO/STOP responses missing, duplicated or out of order")
                    # Pins was decoded from the recorded serial bytes; include the capture timestamp.
                    boundary[n]=dict(pins,host_ns=stamp)
                if n==2:
                    go_ack = row["flags"]==1 and 1<=row["depth"]<=16
                if n>=100:
                    periodic_reports+=1
                    if "wall_faster_ppm" in row:
                        raw_depth=pins["depth"]
                        require(0<=raw_depth<=16,"invalid raw FIFO depth")
                        phase_depths.append(raw_depth)
                        if len(phase_depths)==3:
                            median=sorted(phase_depths)[1]
                            goal=max(-100,min(100,previous_trim))
                            if median!=fifo_target:
                                amount=min(2000,1000*abs(fifo_target-median)-500)
                                goal=amount if median<fifo_target else -amount
                            previous_trim=max(previous_trim-250,min(previous_trim+250,goal))
                        if meta.get("wall_pacing"):
                            require(row["wall_faster_ppm"]==previous_trim and
                                    row["pace_send_ns"]>=stamp and row["pace_source_ns"]>0,
                                    "native wall trim differs from independently decoded FIFO response")
                            pace_ref=row["pace_source_ns"]
                        else:
                            # Captures made during first integration predate the versioned rate law.
                            previous_trim=row["wall_faster_ppm"]
                        commanded_ppm.add(previous_trim)
                        counts["pacing_reports"]+=1
            elif kind == "spi":
                require(n in axes_by_seq, "SPI observation lacks an offered sensor sample")
                offered, sent_at = axes_by_seq.pop(n)
                require(row["axes"] == offered and stamp >= sent_at, "SPI bytes do not match external sensor")
                latency["sensor_send_to_spi_observation"].append((stamp-sent_at)/1e6)
                require(n == (1 if previous_spi is None else previous_spi + 1), "SPI sensor sequence gap")
                require(95 <= row["duration_us"] < 150, "SPI burst duration outside measurement window")
                if previous_spi_us is None:
                    first_spi_us=row["start_us"]
                else:
                    delta=(row["start_us"]-previous_spi_us)&0xffffffff
                    require(previous_span<=delta<2**31,"SPI transactions overlap or their pin timestamps regressed")
                    spi_intervals.append(delta)
                previous_spi_us,previous_span=row["start_us"],row["duration_us"]
                previous_spi = n
                max_span = max(max_span, row["duration_us"])
            elif kind == "rc":
                expected, phase, sent_at = radio_by_seq.pop(n)
                require(bytes.fromhex(row["frame"]) == expected and stamp >= sent_at, "CRSF UART pin bytes differ")
                latency["pilot_send_to_uart_observation"].append((stamp-sent_at)/1e6)
                require(n == (1 if previous_radio is None else previous_radio + 1), "receiver observation sequence gap")
                previous_radio = n
                if outputs: outputs.receiver(row["start_us"],rc_channels(bytes.fromhex(row["frame"])))
                if phase == "hover-recover":
                    last_rc_before_loss = row["start_us"]
            elif kind == "pwm":
                if outputs: outputs.pins(row["rise_us"],row["oe_mask"])
                require(previous_pwm is None or n == previous_pwm + 1, "PWM capture sequence gap")
                previous_pwm = n
                t = (stamp-go) * 1e-9 if go else 0
                if row["oe_mask"] == 511 and row["valid_mask"] == 511:
                    require(all(999 <= w <= 2001 for w in row["width_us"]) and
                            all(3998 <= p <= 4002 for p in row["period_us"]), "invalid completed PWM pulse")
                    counts["enabled"] += 1
                    if first_active_s is None:
                        first_active_s = t
                if first_active_s is not None and row["oe_mask"] == 0 and cutoff_s is None:
                    cutoff_s, cutoff_board_us = t, row["rise_us"]
                if 8.2 <= t <= 8.9:
                    counts["reconnect_pwm"] += 1
                    if row["oe_mask"]:
                        disabled_after_reconnect = False
                if "forwarded_ns" in row:
                    pwm_by_seq[n] = row["width_us"] if row["oe_mask"] else [0]*9
                    pwm_by_seq.pop(n-512, None)
    require(next(sent,None) is None and next(received,None) is None and next(controls,None) is None,
            "unjournaled trailing J13 traffic")
    require(first is not None and last["arrival_ns"] > first["arrival_ns"], "missing live trajectory")
    factor = (last["sim_ns"]-first["sim_ns"])/(last["arrival_ns"]-first["arrival_ns"])
    require(tuple(boundary)==(1,2,3), "missing raw START/GO/STOP confirmation")
    initial,enabled,final=(boundary[n] for n in (1,2,3))
    require(initial==meta["initial"] and final==meta["final"],"fixture summary differs from raw START/STOP status")
    counter_names=("ticks","released","consumed","missed","unread","bad_frames","tx_dropped")
    require(not any(initial[k] for k in (*counter_names,"depth","flags","rc_seen")) and
            not any(enabled[k] for k in counter_names),"fixture did not begin at a clean acquisition epoch")
    elapsed=(final["time_us"]-enabled["time_us"])&0xffffffff
    require(elapsed>0 and spi_intervals and
            ((first_spi_us-enabled["time_us"])&0xffffffff)<=elapsed and
            ((previous_spi_us-enabled["time_us"])&0xffffffff)<=elapsed,
            "SPI capture is outside the raw GO/STOP time interval")
    observed_rate=final["ticks"]*1e6/elapsed
    intervals=sorted(spi_intervals)
    checks.update(realtime=.98 <= factor <= 1.02,
                  sensor_spi=0 <= counts["plant"] - counts["spi"] <= 17 and counts["spi"] == final["consumed"],
                  receiver_uart=counts["rc"] == counts["pilot"] == final["rc_seen"],
                  spi_pin_duration=95 <= max_span < 150,
                  actuator_echo=counts["plant_echo"] >= .98*counts["plant"] and not counts["plant_stale"],
                  fixture_counters=go_ack and final["ticks"]==final["released"] and
                  0<=final["released"]-final["consumed"]<=1 and all(final[k] == 0 for k in (
                      "flags", "missed", "unread", "bad_frames", "tx_dropped")),
                  shutdown_receiver=meta.get("shutdown_rc_observed") is True)
    medians = motion.medians(motion.body)
    if meta.get("wall_pacing") or counts["pacing_reports"]:
        checks["physical_clock_discipline"]=(enabled["depth"]==fifo_target and
            periodic_reports==counts["pacing_reports"]>0 and
            (len(commanded_ppm)==1 or any(k for k in phase_counts)))
    if meta["source"] in ("scripted-crsf", "xbox-replay"):
        lag = None if last_rc_before_loss is None or cutoff_board_us is None else (
            (cutoff_board_us - last_rc_before_loss) & 0xffffffff)
        checks.update(explicit_arm=first_active_s is not None and 1 <= first_active_s < 1.5,
                      commanded_motion=all(motion.directions().values()),
                      takeoff=max_alt > .02, receiver_loss=lag is not None and 100_000 <= lag <= 120_000
                      and 7.0 <= cutoff_s <= 7.2,
                      reconnect_disarmed=disabled_after_reconnect and cutoff_s is not None
                      and counts["reconnect_pwm"] > 0)
    else:
        lag = None
    if xbox:
        xbox.finish()
        xbox_output = outputs.finish()
        checks["controller_to_receiver"] = counts["controller_frames"] == xbox.frames
        checks["receiver_to_output_enable"] = True  # finish() checked every captured OE mask
    else:
        xbox_output = None
    if reserve is not None:
        checks["causal_sensor_playout"]=playout_origin is not None
    return dict(checks=checks, counts=dict(counts), realtime_factor=factor, peak_rise_m=max_alt,
                sensor_playout_reserve_ns=reserve,
                maximum_playout_lateness_ms=playout_late_ns/1e6 if reserve is not None else None,
                minimum_sensor_headroom_at_due_ms=min_arrival_headroom/1e6 if min_arrival_headroom is not None else None,
                wall_pacing_samples_by_ppm=dict(phase_counts),
                max_spi_cs_us=max_span, relative_arrival_lag_max_ms=max_age/1e6,
                fixture_run_us=elapsed,fixture_observed_tick_hz=observed_rate,
                spi_interburst_us=dict(n=len(intervals),minimum=intervals[0],median=statistics.median(intervals),
                                       p99=intervals[math.ceil(.99*len(intervals))-1],maximum=intervals[-1]),
                relative_arrival_lag_last_second_median_ms=statistics.median(recent_ages)/1e6,
                first_active_s=first_active_s, receiver_loss_cutoff_us=lag, median_body_rates_rad_s=medians,
                pilot_flight_observed=active_stick_seen and first_active_s is not None and max_alt > .02,
                xbox_output_intervals=xbox_output,
                workstation_latency_ms={name: latency_ms(samples) for name,samples in latency.items()})


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    folder = parser.parse_args().capture
    result = audit(folder, json.loads((folder / "result.json").read_bytes()))
    print(json.dumps(result, indent=2))
    raise SystemExit(not all(result["checks"].values()))
