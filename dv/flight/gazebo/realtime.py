"""Run the Stallion on the physical Nexys at wall-clock speed with external receiver input."""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import time

from board_link import bmi_counts
from capture_writer import CaptureWriter
from receiver import Pilot, scripted_pilot
from runtime import BUILD, GZ, ROOT
from run import program
from sensor_playout import SensorPlayout, source_delays

PREFILL = 10  # 20 ms flight operating point. The separate 14-slot stress profile uses 28 ms.
RECORDED_SOURCES = ("assisted-incident", "assisted-ringdown")
VTOL_SOURCES = ("vtol-script", "vtol-buttons", "vtol-airplane", "vtol-yaw-release", "xbox-vtol")
ASSISTED_SOURCES = (*VTOL_SOURCES, "assisted-script", "xbox-assisted", "assisted-reversals", *RECORDED_SOURCES)
FLIGHT_PROFILES = {
    "altitude-script": "gazebo-realtime-altitude500", "xbox-altitude": "gazebo-realtime-altitude500",
    **dict.fromkeys(ASSISTED_SOURCES, "gazebo-realtime-position500"),
    **dict.fromkeys(VTOL_SOURCES, "gazebo-realtime-vtol500"),
}


class FifoPacing:
    """Slow bounded wall pacing from independently timed physical STATUS observations."""
    def __init__(self, target=PREFILL):
        if target not in (10,14):
            raise ValueError("Choose a qualified FIFO target of 10 or 14 samples")
        self.target=target
        self.depths = deque(maxlen=3)
        self.faster_ppm = 0

    def observe(self, depth):
        if type(depth) is not int or not 0 <= depth <= 16:
            raise ValueError("Invalid physical FIFO depth")
        self.depths.append(depth)
        if len(self.depths)==3:
            error = self.target - statistics.median(self.depths)
            # At target retain at most 100 ppm of the previous correction to track a small
            # oscillator offset. Only a median crossing the target reverses that bias.
            outside = max(0, abs(error)-.5)
            if error:
                requested = min(2000, round(1000*outside)) * (1 if error>0 else -1)
            else:
                requested = max(-100, min(100, self.faster_ppm))
            self.faster_ppm += max(-250, min(250, requested-self.faster_ppm))
        return self.faster_ppm


def write_event(stream, row):
    stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")


def wait_status(link, sequence, events):
    end = time.monotonic() + 2
    while time.monotonic() < end:
        item = link.receive(.05)
        if item:
            write_event(events, item)
            if item["kind"] == "status" and item["seq"] == sequence:
                if item["rate"] != 500 or item["capabilities"] != 7:
                    raise ValueError("unexpected board streaming capabilities")
                return item
    raise TimeoutError("timed out waiting for the streaming fixture")


class CameraOrbit:
    """Orbit the Gazebo chase camera around the aircraft using the right Xbox stick."""
    def __init__(self, offset):
        x, y, z = offset
        self.radius = math.sqrt(x*x + y*y + z*z)
        self.azimuth = math.atan2(y, x)
        self.elevation = math.asin(max(-1., min(1., z / self.radius)))
        self.previous_r3 = False

    def update(self, reading, state, dt):
        from xbox_pilot import XINPUT, stick_position
        if not reading or not reading.get("valid") or reading.get("profile") != XINPUT:
            self.previous_r3 = False
            return None
        raw = reading.get("raw")
        if not raw or len(raw) != 8:
            return None
        buttons, rx_raw, ry_raw = raw[1], raw[6], raw[7]
        r3 = bool(buttons & 0x0080)
        rx = stick_position(rx_raw / (32768. if rx_raw < 0 else 32767.))
        ry = stick_position(ry_raw / (32768. if ry_raw < 0 else 32767.))
        changed = False
        if r3 and not self.previous_r3 and state and "quaternion_wxyz" in state:
            w, x, y, z = state["quaternion_wxyz"]
            yaw = math.atan2(2*(w*z + x*y), 1 - 2*(y*y + z*z))
            self.azimuth = (yaw + 2*math.pi) % (2*math.pi) - math.pi
            self.elevation = math.radians(10.)
            changed = True
        elif rx != 0. or ry != 0.:
            self.azimuth = (self.azimuth - rx * 2.2 * dt + math.pi) % (2*math.pi) - math.pi
            self.elevation = max(math.radians(-45.), min(math.radians(78.), self.elevation - ry * 1.5 * dt))
            changed = True
        self.previous_r3 = r3
        if not changed:
            return None
        c = math.cos(self.elevation)
        return (self.radius * c * math.cos(self.azimuth),
                self.radius * c * math.sin(self.azimuth),
                self.radius * math.sin(self.elevation))


def flight_session(plant, link, duration, pilot_source, events, take_view=None, pilot_period=.02,
                   fifo_target=PREFILL, playout=None, camera_orbit=None):
    import stream_wire as wire

    session = link.session
    imu_seq = 0
    rc_seq = 0
    next_radio = 0
    next_status = 0
    start = None
    phase = None
    last_pwm = 0
    last_source = None
    status_seq = 100
    pacing = FifoPacing(fifo_target)
    go_confirmed = False
    stop_seq = stop_rc_us = off_after_stop_us = None
    stop_started = None
    while True:
        state = plant.recv(timeout=.25)
        if state is None:
            raise TimeoutError("Gazebo sensor stream stalled")
        playout_record = playout.release(state) if playout else {}
        now = time.perf_counter_ns()
        seconds = (now - start) / 1e9 if start else 0
        if start and seconds >= duration and stop_seq is None:
            stop_started = now
            rc_seq += 1
            stop_seq = rc_seq
            neutral = Pilot()
            stamp = link.send(wire.pilot(session, stop_seq, neutral.frame()))
            write_event(events, dict(kind="pilot", seq=stop_seq, host_ns=stamp, phase="shutdown",
                                     channels=neutral.channels(), frame=neutral.frame().hex()))
        # The PC may receive more than one pin capture in a USB transfer.
        while (item := link.receive()) is not None:
            if item["kind"] == "rc" and item["seq"] == stop_seq:
                if item["frame"] != Pilot().frame().hex():
                    raise ValueError("UART1 failed to receive the final disarm frame intact")
                stop_rc_us = item["start_us"]
            if item["kind"] == "status" and item["seq"] == 2:
                if item["flags"] != 1:
                    raise ValueError(f"FPGA rejected the 500 Hz stream start: {item}")
                go_confirmed = True
                print("Nexys acknowledged the live 500 Hz Gazebo sensor stream.", flush=True)
            if go_confirmed and item["kind"]=="status" and item["seq"]>=100:
                item["wall_faster_ppm"] = pacing.observe(item["depth"])
                item["pace_send_ns"],item["pace_source_ns"]=plant.pace(item["seq"],item["wall_faster_ppm"])
            if item["kind"] == "pwm":
                if item["seq"] <= last_pwm:
                    raise ValueError("board PWM frame number did not advance")
                last_pwm = item["seq"]
                width = None
                if item["oe_mask"] == 0:
                    width = [0] * 9
                    if stop_rc_us is not None and 620 <= ((item["rise_us"] - stop_rc_us) & 0xffffffff) < 2**31:
                        off_after_stop_us = item["rise_us"]
                elif item["oe_mask"] == item["valid_mask"] == 511:
                    if not all(999 <= v <= 2001 for v in item["width_us"]):
                        raise ValueError("PWM pin width out of range")
                    if not all(3998 <= v <= 4002 for v in item["period_us"]):
                        raise ValueError("PWM pin period out of range")
                    width = item["width_us"]
                if width is not None:
                    item["forwarded_ns"] = plant.pwm(item["seq"], width)
            write_event(events, item)
        if start and seconds >= .25 and not go_confirmed:
            raise TimeoutError("FPGA did not acknowledge the running sensor clock")
        if last_source is not None and state["seq"] != last_source + 1:
            raise ValueError(f"Gazebo sensor sequence jumped from {last_source} to {state['seq']}")
        last_source = state["seq"]
        imu_seq += 1
        axes = bmi_counts(state["accel"], state["gyro"])
        sent = link.send(wire.imu(session, imu_seq, state["seq"] & 0xffffffff,
                                  state["applied_pwm_seq"] & 0xffffffff, axes))
        write_event(events, dict(kind="plant", input_seq=imu_seq, host_ns=sent,
                                 flight_s=seconds, axes=axes, state=state, **playout_record))
        if take_view and state["output_enabled"] and state["position"][2] > .20:
            take_view()
            take_view = None
        if off_after_stop_us is not None:
            break
        if stop_started is not None and now - stop_started > 150_000_000:
            raise TimeoutError("no confirmed firmware output disable after final receiver command")
        incident = hasattr(pilot_source, "next_due_s")
        radio_due = (start and seconds >= pilot_source.next_due_s) if incident else now >= next_radio
        if stop_seq is None and radio_due:
            if hasattr(pilot_source, "sample_pilot"):
                label, pilot = pilot_source.sample_pilot(seconds, state)
            else:
                label, pilot = pilot_source(seconds)
            if hasattr(pilot_source, "last_reading"):
                write_event(events, dict(kind="gamepad", host_ns=now, poll_end_ns=time.perf_counter_ns(), flight_s=seconds,
                                         reading=pilot_source.last_reading,
                                         next_radio_seq=rc_seq+1 if pilot is not None else None))
                if camera_orbit is not None:
                    offset = camera_orbit.update(pilot_source.last_reading, state, pilot_period)
                    if offset is not None:
                        plant.camera_offset(*offset)
            if label != phase:
                print(f"{seconds:6.2f}s  {label}", flush=True)
                phase = label
            if pilot is not None:
                rc_seq += 1
                packet = pilot.frame()
                stamp = link.send(wire.pilot(session, rc_seq, packet))
                write_event(events, dict(kind="pilot", seq=rc_seq, host_ns=stamp,
                                         phase=phase, channels=pilot.channels(), frame=packet.hex(),
                                         **getattr(pilot_source, "diagnostics", {})))
            period_ns = int(pilot_period * 1e9)
            if not next_radio:
                next_radio = now
            next_radio += (1 + (now - next_radio) // period_ns) * period_ns
        if imu_seq == fifo_target:
            # Queue genuine Gazebo history before starting the independent hardware clock.
            link.send(wire.encode(wire.GO, session, 2))
            start = time.perf_counter_ns()
            write_event(events, dict(kind="go", host_ns=start))
            next_status = start + 500_000_000
        if start and now >= next_status:
            link.send(wire.encode(wire.STATUS, session, status_seq))
            status_seq += 1
            next_status = now + 500_000_000
    return dict(imu_offered=imu_seq, radio_offered=rc_seq, elapsed_s=seconds, last_pwm_seq=last_pwm,
                shutdown_rc_us=stop_rc_us, shutdown_zero_oe_us=off_after_stop_us)


def emergency_disarm(link, events):
    import stream_wire as wire
    seq = (link.last_pilot_seq + 1) & 0xffffffff
    frame = Pilot().frame()
    link.send(wire.pilot(link.session, seq, frame))
    deadline = time.monotonic() + .15
    while time.monotonic() < deadline:
        item = link.receive(.005)
        if item:
            write_event(events, item)
            if item["kind"] == "rc" and item["seq"] == seq:
                return item["frame"] == frame.hex()
    return False


def select_flight_endpoint(release, port, *, transport="auto", ethernet=None):
    """Choose Ethernet by default when the bench release provides it, or UART for debug."""
    if transport not in ("auto", "ethernet", "uart"):
        raise ValueError(f"unsupported transport {transport!r}")
    if transport == "uart" and ethernet:
        raise ValueError("--transport uart cannot be combined with --ethernet")
    config = release.get("ethernet") if isinstance(release, dict) else None
    release_udp = f"udp://{config['board']}:{config['udp_port']}" if config else None
    if ethernet:
        if not release_udp or ethernet != release_udp:
            raise ValueError("requested Ethernet endpoint differs from the bench release")
        return "ethernet", release_udp
    if transport == "uart":
        return "uart", port
    if transport == "ethernet":
        if not release_udp:
            raise ValueError("--transport ethernet requires an Ethernet-capable bench release")
        return "ethernet", release_udp
    if release_udp:
        return "ethernet", release_udp
    return "uart", port


def record_capture_hashes(folder, report):
    for name in ("events.jsonl", "uart.wire"):
        key = name + "_sha256"
        if key not in report and (folder / name).is_file():
            with (folder / name).open("rb") as data:
                report[key] = hashlib.file_digest(data, "sha256").hexdigest()


def capture(args, pilot_source=scripted_pilot):
    from live_plant import LivePlant
    from stream_link import StreamLink
    import stream_wire as wire

    folder = args.output.resolve()
    folder.relative_to(BUILD)
    folder.mkdir(parents=True, exist_ok=False)
    report = dict(status="failed", source=args.source, duration_s=args.duration,
                  wall_pacing=f"fifo{args.fifo_target}-v1",
                  commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip())
    vtol_hover = getattr(args,"vtol_hover",False)
    if args.source in ("xbox-assisted", "xbox-vtol"):
        report["bumper_yaw"] = True
    if args.source == "xbox-vtol":
        report["y_button_events"] = True
        report["vtol_acro"] = True
    if vtol_hover:
        report["vtol_hover_regression"] = True
    sources = [p for sub in (ROOT / "dv/flight/gazebo", ROOT / "sw/flight")
               for p in sub.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    report["source_sha256"] = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in sources}
    try:
        playout = SensorPlayout() if args.source in ASSISTED_SOURCES else None
        if playout:
            report["sensor_playout_ns"] = playout.reserve_ns
        if args.source in RECORDED_SOURCES:
            original = args.incident_capture.resolve()
            report["incident_capture"] = original.relative_to(ROOT).as_posix()
            origin_receipt = json.loads((original / "result.json").read_bytes())
            report["incident_events_sha256"] = origin_receipt["events.jsonl_sha256"]
            report["incident_wire_sha256"] = origin_receipt["uart.wire_sha256"]
            if args.replay_sensor_delays:
                playout = SensorPlayout(source_delays(original))
                report["incident_sensor_delay_samples"] = len(playout.delays)
        bench_release = getattr(args,"bench_release",None)
        flight_transport, flight_endpoint = "uart", args.port
        if bench_release:
            from firmware_upload import inputs, prepare
            release, _ = inputs(bench_release,args.firmware)
            flight_transport, flight_endpoint = select_flight_endpoint(
                release, args.port,
                transport=getattr(args, "transport", "auto"),
                ethernet=getattr(args, "ethernet", None),
            )
            if args.bitstream:
                report.update(program(args.bitstream,folder,realtime=True,reloadable_release=bench_release))
            report["loader"] = prepare(args.port,folder,bench_release,args.firmware,
                                       force_stop=getattr(args,"force_stop",False),
                                       required_profile="gazebo-realtime-vtol500" if vtol_hover else FLIGHT_PROFILES.get(args.source))
        else:
            report.update(program(args.bitstream, folder, realtime=True))
        with ExitStack() as stack:
            events = stack.enter_context(CaptureWriter(folder / "events.jsonl"))
            serial_log = stack.enter_context(CaptureWriter(folder / "uart.wire", binary=True))
            scenery = getattr(args,"scenery",None) or ("rural" if args.source.startswith("xbox") and not args.headless else "field")
            report["scenery"] = scenery
            plant = stack.enter_context(LivePlant(folder, gui=not args.headless, navigation=args.source in ASSISTED_SOURCES,
                                                  rural=scenery == "rural"))
            if bench_release:
                # A separate epoch prevents loader acknowledgments being accepted as flight traffic.
                flight_id = report["loader"]["session"] % 65535 + 1
                link = stack.enter_context(StreamLink(flight_endpoint,serial_log,session=flight_id))
            else:
                link = stack.enter_context(StreamLink(args.port, serial_log))
            report["session"] = link.session
            report["flight_transport"] = flight_transport
            report["transport"] = getattr(link.port, "settings", {"port": args.port, "baud": wire.BAUD})
            print(f"Flight transport: {flight_transport.upper()} ({flight_endpoint}); loader/debug UART: {args.port}",
                  flush=True)
            link.send(wire.encode(wire.START, link.session, 1))
            report["initial"] = wait_status(link, 1, events)
            warmup = 0
            while True:
                try:
                    plant.recv(timeout=0)
                    warmup += 1
                except (BlockingIOError, TimeoutError):
                    break
            report["pre_session_samples_discarded"] = warmup
            views = []
            camera = stack.enter_context(ThreadPoolExecutor(max_workers=1)) if not args.headless else None
            def take_view():
                views.append(camera.submit(plant.runtime.snapshot, "airborne"))
            camera_orbit = CameraOrbit(plant.runtime.follow_offset) if (not args.headless and args.source in ("xbox-assisted", "xbox-vtol")) else None
            try:
                report["flight"] = flight_session(plant, link, args.duration, pilot_source, events,
                                                  take_view if camera else None,fifo_target=args.fifo_target,playout=playout,
                                                  camera_orbit=camera_orbit)
            finally:
                report["shutdown_rc_observed"] = "flight" in report
                if not report["shutdown_rc_observed"]:
                    try:
                        report["emergency_disarm_uart_echo"] = emergency_disarm(link, events)
                    except Exception as exc:
                        report["emergency_disarm_error"] = str(exc)
                try:
                    link.send(wire.encode(wire.STOP, link.session, 3))
                    report["final"] = wait_status(link, 3, events)
                    while (item := link.receive(.025)) is not None:
                        write_event(events, item)
                except Exception as exc:
                    if report["shutdown_rc_observed"]:
                        raise
                    report["emergency_stop_error"] = str(exc)
            if not args.headless:
                report["view"] = ("airborne/" + views[0].result(timeout=20) if views else
                                  "view/" + plant.runtime.snapshot())
            events.flush()
            plant.runtime.execute("python3", GZ + "/plot_live.py", plant.runtime.output)
        if args.source in (*RECORDED_SOURCES, "assisted-reversals"):
            from incident_audit import audit
        elif args.source == "vtol-script":
            from vtol_audit import audit
        elif args.source == "vtol-buttons":
            from vtol_buttons import audit
        elif args.source == "vtol-airplane":
            from airplane_audit import audit
        elif args.source == "vtol-yaw-release":
            from check_hover_yaw import audit_board as audit
        elif args.source == "assisted-script":
            from assisted_audit import audit
        elif args.source == "altitude-script":
            from altitude_audit import audit
        else:
            from realtime_audit import audit
        record_capture_hashes(folder, report)
        report["audit"] = audit(folder, report)
        report["status"] = "passed" if all(report["audit"]["checks"].values()) else "failed"
    except (Exception, KeyboardInterrupt) as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        record_capture_hashes(folder, report)
        (folder / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: report[k] for k in ("status", "error", "flight", "audit") if k in report}, indent=2))
    return int(report["status"] != "passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bitstream", type=Path, help="program the fixture using Vivado JTAG")
    parser.add_argument("--bench-release", type=Path, help="attach to this qualified reloadable fixture over J13")
    parser.add_argument("--firmware", type=Path, help="verify, load as needed, and cold-boot this user flash image")
    parser.add_argument("--force-stop",action="store_true",help="explicitly take over a running reloadable fixture")
    parser.add_argument("--port", default="COM3")
    parser.add_argument("--transport", choices=("auto", "ethernet", "uart"), default="auto",
                        help="host-to-FPGA flight I/O MUX (auto prefers Ethernet when the bench release provides it; uart keeps J13 debug flight I/O)")
    parser.add_argument("--ethernet", metavar="UDP_ENDPOINT",
                        help="explicit Ethernet UDP endpoint (optional when --bench-release specifies Ethernet); --port still loads firmware")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--duration", type=float, help="seconds; assisted Xbox defaults to 900")
    parser.add_argument("--pilot", choices=("script", "xbox", "xbox-replay", *FLIGHT_PROFILES), default="script")
    parser.add_argument("--slot", type=int, default=0, help="Windows game controller index")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--scenery", choices=("field","rural"), help="Xbox GUI defaults to the rural airfield")
    parser.add_argument("--vtol-hover", action="store_true",
                        help="run an assisted hover regression on the transition-capable firmware")
    parser.add_argument("--incident-capture",type=Path,help="original physical Xbox session for assisted-incident replay")
    parser.add_argument("--replay-sensor-delays",action="store_true",help="withhold fresh incident replay samples according to the recorded sensor availability")
    parser.add_argument("--fifo-target",type=int,choices=(10,14),
                        help="board FIFO samples; default 14 for position-assisted flight, 10 otherwise")
    args = parser.parse_args()
    if args.ethernet and (not args.bench_release or not args.ethernet.startswith("udp://")):
        parser.error("--ethernet requires a UDP endpoint and a reloadable bench release")
    if args.transport == "uart" and args.ethernet:
        parser.error("--transport uart cannot be combined with --ethernet")
    if args.transport == "ethernet" and not args.bench_release:
        parser.error("--transport ethernet requires an Ethernet-capable --bench-release")
    if args.port.startswith("udp://"):
        parser.error("--port selects the physical UART loader; use --transport ethernet or --ethernet for flight datagrams")
    if bool(args.bench_release)!=bool(args.firmware) or not (args.bench_release or args.bitstream):
        parser.error("use --bitstream for the fixed fixture or both --bench-release and --firmware for the loader")
    if args.force_stop and not args.bench_release:
        parser.error("--force-stop applies to a reloadable fixture")
    if args.pilot == "xbox-assisted" and args.firmware:
        # Existing launch commands select the matching Xbox mapping when the
        # user upgrades the firmware. The loader still verifies the image hash.
        manifest = args.firmware.with_name("expected.json")
        if manifest.is_file() and json.loads(manifest.read_bytes()).get("profile") == FLIGHT_PROFILES["xbox-vtol"]:
            args.pilot = "xbox-vtol"
    args.source = "scripted-crsf" if args.pilot == "script" else args.pilot
    if args.vtol_hover and args.source not in (*RECORDED_SOURCES, "assisted-script","assisted-reversals"):
        parser.error("--vtol-hover requires an assisted hover regression source")
    if args.fifo_target is None:
        args.fifo_target = 14 if args.source in ASSISTED_SOURCES else PREFILL
    if args.source in (*RECORDED_SOURCES, "assisted-reversals") and args.fifo_target != 14:
        parser.error("the assisted replay checks require a 14-sample FIFO target")
    if (args.source in RECORDED_SOURCES) != bool(args.incident_capture):
        parser.error("recorded flight modes require --incident-capture")
    if args.replay_sensor_delays and args.source != "assisted-incident":
        parser.error("--replay-sensor-delays requires assisted-incident")
    if args.source in RECORDED_SOURCES:
        from assisted_incident import IncidentRadio
        source = IncidentRadio.from_capture(args.incident_capture)
        if args.vtol_hover:
            from assisted_pilot import AssistedRadio
            source.extension = AssistedRadio(vtol=True)
        if args.duration is None:
            args.duration = source.duration_s
        if args.duration < source.duration_s:
            parser.error("duration must cover the complete incident")
    if args.pilot in FLIGHT_PROFILES and (not args.bench_release or args.bitstream):
        parser.error("hold sessions require a running reloadable fixture, --bench-release and --firmware")
    if args.duration is None:
        args.duration = {"xbox": 300, "xbox-altitude": 300, "altitude-script": 85,
                         "xbox-assisted": 900, "xbox-vtol": 900, "vtol-script": 85, "vtol-buttons": 85,
                         "vtol-airplane": 88, "vtol-yaw-release": 40, "assisted-script": 85, "assisted-reversals": 55}.get(args.pilot, 10)
    if not 10 <= args.duration <= 3600:
        parser.error("use 10 to 3600 seconds to cover the receiver-loss scenario")
    if args.pilot == "altitude-script":
        from altitude_pilot import AltitudeRadio
        return capture(args, AltitudeRadio())
    if args.pilot == "vtol-script":
        from assisted_pilot import AssistedRadio, VTOL
        return capture(args, AssistedRadio(scenario=VTOL, vtol=True))
    if args.pilot in ("vtol-buttons", "vtol-airplane", "vtol-yaw-release"):
        from assisted_pilot import AssistedRadio
        if args.pilot == "vtol-buttons":
            from vtol_buttons import button_scenario
            scenario = tuple(button_scenario())
        elif args.pilot == "vtol-airplane":
            from airplane_audit import AIRPLANE as scenario
        else:
            from check_hover_yaw import YAW_RELEASE as scenario
        return capture(args, AssistedRadio(scenario=scenario, vtol=True))
    if args.pilot == "assisted-script":
        from assisted_pilot import AssistedRadio
        return capture(args, AssistedRadio(vtol=args.vtol_hover))
    if args.pilot == "assisted-reversals":
        from assisted_pilot import AssistedRadio, REVERSALS
        return capture(args, AssistedRadio(scenario=REVERSALS,vtol=args.vtol_hover))
    if args.pilot in RECORDED_SOURCES:
        return capture(args, source)
    if args.pilot in ("xbox", "xbox-altitude", "xbox-assisted", "xbox-vtol"):
        from xbox_pilot import BackgroundXbox
        assisted = args.pilot in ("xbox-assisted", "xbox-vtol")
        with BackgroundXbox(slot=args.slot, assisted=assisted,
                           vtol=args.pilot == "xbox-vtol", bumper_yaw=assisted,
                           acro=args.pilot == "xbox-vtol") as source:
            if args.pilot in ("xbox-assisted","xbox-vtol"):
                from assisted_pilot import AssistedRadio
                return capture(args, AssistedRadio(source,vtol=args.pilot=="xbox-vtol"))
            if args.pilot == "xbox-altitude":
                from altitude_pilot import AltitudeRadio
                return capture(args, AltitudeRadio(source))
            return capture(args, source)
    if args.pilot == "xbox-replay":
        from xbox_pilot import XboxReplay
        return capture(args, XboxReplay())
    return capture(args)


if __name__ == "__main__":
    sys.exit(main())
