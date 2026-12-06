"""Read a Bluetooth Xbox 1708 on Windows and map its controls to the bench receiver."""
import argparse
import ctypes
from dataclasses import dataclass
import json
import math
import multiprocessing
from pathlib import Path
import sys
import threading
import time

from receiver import AssistedDemand, Pilot, scripted_pilot
from xbox_xinput import XInputPad


DEAD_ZONE = .10
PROFILE = "winmm-xbox-1708-bt"
XINPUT = "xinput-xbox-1708-bt"
AXES = ("x", "y", "z", "r", "u", "v")


class JoyInfo(ctypes.Structure):
    _fields_ = [(k, ctypes.c_uint32) for k in
                ("size", "flags", *AXES, "buttons", "number", "pov", "reserved1", "reserved2")]


class JoyCaps(ctypes.Structure):
    _fields_ = [("mid", ctypes.c_uint16), ("pid", ctypes.c_uint16),
                ("name", ctypes.c_wchar*32), *[(k, ctypes.c_uint32) for k in
                "xmin xmax ymin ymax zmin zmax buttons period_min period_max rmin rmax "
                "umin umax vmin vmax flags max_axes axes max_buttons".split()],
                ("regkey", ctypes.c_wchar*32), ("oem", ctypes.c_wchar*260)]


def supported(caps):
    return ((caps.mid, caps.pid, caps.axes, caps.buttons) == (0x045e, 0x02e0, 6, 10) and
            all((getattr(caps, k+"min"), getattr(caps, k+"max")) == (0, 65535) for k in AXES))


class WinMMPad:
    def __init__(self, slot=0):
        if sys.platform != "win32":
            raise OSError("the Bluetooth controller reader requires Windows")
        if slot not in range(16):
            raise ValueError("WinMM slot must be 0..15")
        self.slot = slot
        self.mm = ctypes.WinDLL("winmm")
        self.mm.joyGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(JoyCaps), ctypes.c_uint]
        self.mm.joyGetPosEx.argtypes = [ctypes.c_uint, ctypes.POINTER(JoyInfo)]
        self.mm.joyGetDevCapsW.restype = self.mm.joyGetPosEx.restype = ctypes.c_uint
        self.identity = None
        self.profile = PROFILE
        self.xi = None

    def __call__(self):
        caps = JoyCaps()
        self.profile = PROFILE
        if self.mm.joyGetDevCapsW(self.slot, ctypes.byref(caps), ctypes.sizeof(caps)):
            self.identity = None
            return None
        self.identity = dict(slot=self.slot, vid=caps.mid, pid=caps.pid, axes=caps.axes,
                             buttons=caps.buttons, name=caps.name)
        if (caps.mid,caps.pid,caps.axes,caps.buttons) == (0x045e,0x02e0,5,16):
            self.profile = XINPUT
            if self.xi is None:
                self.xi = XInputPad()
            raw, self.identity = self.xi.read(self.identity)
            return raw
        if not supported(caps):
            return None
        info = JoyInfo()
        info.size, info.flags = ctypes.sizeof(info), 0xff
        if self.mm.joyGetPosEx(self.slot, ctypes.byref(info)):
            return None
        return tuple(getattr(info, key) for key in (*AXES, "buttons", "pov"))


def stick_position(value):
    return math.copysign(max(0., abs(value)-DEAD_ZONE)/(1-DEAD_ZONE), value)


def valid_report(raw, profile=PROFILE):
    if not isinstance(raw,(tuple,list)) or len(raw)!=8 or any(type(n) is not int for n in raw):
        return False
    if profile == XINPUT:
        return (0 <= raw[0] <= 0xffffffff and 0 <= raw[1] <= 0xffff and
                all(0 <= n <= 255 for n in raw[2:4]) and all(-32768 <= n <= 32767 for n in raw[4:]))
    return (profile == PROFILE and all(0 <= n <= 65535 for n in raw) and raw[6]<1024 and
            tuple(raw[:6]) != (32767,)*6)


def is_menu(raw, profile=PROFILE):
    return valid_report(raw, profile) and bool(raw[1] & 0x0010 if profile == XINPUT else raw[6] & 0x0080)


@dataclass
class XboxPilot:
    """A callable receiver source. record(row) can journal every poll, including loss."""
    reader: object = None
    record: object = None
    slot: int = 0
    assisted: bool = False
    vtol: bool = False
    bumper_yaw: bool = False
    acro: bool = False

    def __post_init__(self):
        if self.reader is None:
            self.reader = WinMMPad(self.slot)
        self.reset_ticks = 0
        self.reset_arm()
        self.last_reading = None
        self.profile = None

    def reset_arm(self):
        self.previous_a = None
        self.arm_low = self.armed = False
        self.previous_y = None
        self.y_level = False

    def consume(self, seconds, raw, phase=None, profile=PROFILE):
        if profile != self.profile:
            self.reset_arm()
            self.reset_ticks = 0
        self.profile = profile
        valid = valid_report(raw, profile) and (not self.assisted or profile == XINPUT)
        if not valid:
            self.reset_arm()
            self.reset_ticks = 0
            label, pilot = "controller-lost", None
        else:
            if profile == XINPUT:
                _, buttons, left_trigger, trigger, left_x, left_y, right_x, right_y = raw
                a, b, menu = bool(buttons & 0x1000), bool(buttons & 0x2000), bool(buttons & 0x0010)
                throttle = trigger/255.
                def signed(v):
                    return stick_position(v/(32768. if v<0 else 32767.))
                roll, pitch, yaw = signed(right_x),signed(right_y),-signed(left_x)
            else:
                left_x, _, _, trigger, right_y, right_x, buttons, _ = raw
                a, b, menu = bool(buttons & 1), bool(buttons & 2), bool(buttons & 0x0080)
                throttle = trigger/65535.
                def unsigned(v):
                    return stick_position((v-32767.5)/32767.5)
                roll, pitch, yaw = unsigned(right_x),-unsigned(right_y),-unsigned(left_x)
            if menu:
                self.reset_ticks = 10
            elif self.reset_ticks > 0:
                self.reset_ticks -= 1
            # The MCU needs CH3 <=240 twice, first with switch low, then high.
            # 4% caps the low-throttle arm request below that receiver threshold.
            low = throttle <= .04
            if self.assisted:
                low = trigger <= 10 and left_trigger <= 10
            was_armed = self.armed
            if b or menu or self.reset_ticks > 0:
                self.armed = False
            elif self.previous_a is False and a and low and self.arm_low:
                self.armed = True
            self.arm_low = low and not self.armed
            self.previous_a = a
            if self.assisted:
                climb = ((trigger if trigger > 10 else 0) - (left_trigger if left_trigger > 10 else 0)) / 255.
                if self.vtol:
                    y = bool(buttons & 0x8000)
                    if not self.armed:
                        self.y_level = False
                    elif was_armed and y and self.previous_y is False:
                        self.y_level = not self.y_level
                    self.previous_y = y
                yaw_left = float(bool(buttons & 0x0100)) - float(bool(buttons & 0x0200)) if self.bumper_yaw else -signed(right_x)
                pilot = AssistedDemand(signed(left_x),signed(left_y),yaw_left,climb,
                                       self.armed,y_button_level=self.y_level if self.vtol else None,
                                       acro=self.acro and self.vtol,sim_reset=self.reset_ticks > 0)
            else:
                pilot = Pilot(roll=roll,pitch=pitch,throttle=throttle,yaw=yaw,armed=self.armed)
            label = "armed" if self.armed else "disarmed"
        if phase is not None:
            label = phase
        self.last_reading = dict(profile=profile, source="xbox-replay" if phase is not None else "xbox-input",
                                 host_ns=time.perf_counter_ns(),
                                 flight_s=seconds, phase=label, raw=list(raw) if raw is not None else None,
                                 valid=valid, identity=getattr(self.reader, "identity", None),
                                 channels=list(pilot.channels()) if pilot else None)
        if self.record:
            self.record(self.last_reading)
        return label, pilot

    def __call__(self, seconds):
        raw = self.reader()
        return self.consume(seconds,raw,profile=getattr(self.reader,"profile",PROFILE))


def _controller_samples(reader, period, max_age_ns, stop, clock):
    seq = 0
    cut = None
    previous = None
    previous_profile = None
    previous_identity = None
    while not stop.is_set():
        next_poll = time.perf_counter() + period
        start = clock()
        raw = reader()
        end = clock()
        seq += 1
        identity = getattr(reader, "identity", None)
        profile = getattr(reader,"profile",PROFILE)
        if (not valid_report(raw,profile) or (raw[1]&0x2010 if profile==XINPUT else raw[6]&0x82)
                or (previous is not None and (profile!=previous_profile or identity!=previous_identity))
                or end-start >= max_age_ns or
                (previous is not None and end-previous >= max_age_ns)):
            # Preserve a transient disconnect, B, or Menu press between two receiver ticks.
            cut = dict(seq=seq, raw=list(raw) if raw is not None else None,
                       identity=identity, started_ns=start, finished_ns=end,
                       previous_started_ns=previous, profile=profile, previous_profile=previous_profile,
                       previous_identity=previous_identity)
        previous = start
        previous_profile, previous_identity = profile, identity
        yield seq, cut, start, end, raw, identity, profile
        # Python's Windows sleep uses a high-resolution timer. Event.wait
        # rounds short waits to a system tick. Include the device read
        # in the poll period and never catch up with a burst of reads.
        time.sleep(max(0., next_poll - time.perf_counter()))


def _device_process(factory, slot, period, max_age_ns, stop, mailbox):
    reader = factory(slot)
    for sample in _controller_samples(reader, period, max_age_ns, stop, time.perf_counter_ns):
        # Single latest snapshot with the cumulative most recent interruption.
        # Never queue old controller commands behind the flight loop.
        encoded = json.dumps(sample, separators=(",", ":")).encode()
        with mailbox.get_lock():
            mailbox.get_obj().value = encoded


class BackgroundXbox:
    """Acquire Windows device reports independently of the host sensor loop."""
    def __init__(self, slot=0, record=None, reader=None, period=.005, max_age=.040,
                 clock=time.perf_counter_ns, assisted=False, vtol=False, bumper_yaw=False,
                 acro=False, device_factory=WinMMPad):
        if not 0 < period < max_age < .1:
            raise ValueError("expected 0 < poll period < maximum reading age < 100 ms")
        self.reader = reader
        self.mapper = XboxPilot(reader=reader if reader is not None else lambda: None,
                                assisted=assisted, vtol=vtol, bumper_yaw=bumper_yaw, acro=acro)
        self.record, self.clock = record, clock
        self.period, self.max_age_ns = period, round(max_age*1e9)
        self.mailbox = None
        if reader is None:
            # Raw HID enumeration releases and reacquires the Python interpreter
            # lock repeatedly. Keep it off the process servicing the 500 Hz IMU.
            ctx = multiprocessing.get_context("spawn")
            self.stop = ctx.Event()
            self.mailbox = ctx.Array("c", 256*1024)
            self.worker = ctx.Process(target=_device_process,
                args=(device_factory, slot, period, self.max_age_ns, self.stop, self.mailbox),
                name="Xbox device sampler", daemon=True)
        else:
            self.stop = threading.Event()
            self.lock = threading.Lock()
            self.worker = threading.Thread(target=self._poll, name="Xbox injected input", daemon=True)
        self.sample = None
        self.failure = None
        self.seen_cut = 0
        self.last_reading = None

    def __enter__(self):
        self.worker.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop.set()
        self.worker.join(1.)
        if self.worker.is_alive():
            if self.mailbox is not None:
                self.worker.terminate()
                self.worker.join(1.)
            raise TimeoutError("Xbox sampler did not stop within one second")
        if exc_type is None:
            if self.failure is not None:
                raise RuntimeError("Xbox polling thread failed") from self.failure
            if self.mailbox is not None and self.worker.exitcode:
                raise RuntimeError(f"Xbox sampler exited with code {self.worker.exitcode}")

    def _poll(self):
        try:
            for sample in _controller_samples(self.reader,self.period,self.max_age_ns,self.stop,self.clock):
                with self.lock:
                    self.sample = sample
        except Exception as exc:
            with self.lock:
                self.failure = exc

    def __call__(self, seconds):
        if self.worker.ident is None or self.stop.is_set():
            raise RuntimeError("use BackgroundXbox inside its context manager")
        if self.mailbox is None:
            with self.lock:
                sample, failure = self.sample, self.failure
            if failure is not None:
                raise RuntimeError("Xbox polling thread failed") from failure
        else:
            if self.worker.exitcode is not None:
                raise RuntimeError(f"Xbox sampler exited with code {self.worker.exitcode}")
            lock = self.mailbox.get_lock()
            if lock.acquire(False):
                try:
                    encoded = self.mailbox.get_obj().value
                finally:
                    lock.release()
                if encoded:
                    self.sample = json.loads(encoded)
            # A busy writer can cost one read. Age is always checked against
            # the original acquisition timestamp, including on a repeated read.
            sample = self.sample
        stamp = self.clock()
        seq, cut, start, end, raw, identity, profile = sample or (0,None,None,None,None,None,PROFILE)
        cut_seq = cut["seq"] if cut else 0
        age = stamp-start if start is not None else None
        expired = age is None or age >= self.max_age_ns
        if expired or cut_seq != self.seen_cut:
            self.mapper.reset_arm()
            if not expired and cut and is_menu(cut["raw"], cut["profile"]):
                self.mapper.reset_ticks = 10
            else:
                self.mapper.reset_ticks = 0
        self.seen_cut = cut_seq
        label, pilot = self.mapper.consume(seconds,None if expired else raw,profile=profile)
        self.last_reading = dict(self.mapper.last_reading, identity=identity, host_ns=stamp, read_ns=stamp,
                                 poll_seq=seq, poll_started_ns=start, poll_finished_ns=end,
                                 poll_age_ns=age, max_age_ns=self.max_age_ns, expired=expired,
                                 interlock_cut=cut,
                                 raw=list(raw) if raw is not None else None)
        if self.record:
            self.record(self.last_reading)
        return label, pilot


class XboxReplay(XboxPilot):
    """Drive the same mapper with virtual stick, trigger and button reports in model time."""
    def __init__(self, record=None):
        super().__init__(reader=lambda: None, record=record)

    def __call__(self, seconds):
        phase, target = scripted_pilot(seconds)
        if target is None:
            return self.consume(seconds, None, phase)

        def raw_stick(value):
            value = math.copysign(DEAD_ZONE+(1-DEAD_ZONE)*abs(value), value) if value else 0.
            return round((value+1)*32767.5)

        # A is deliberately held at restored connection. B is asserted in the
        # final disarmed interval. Neither path injects a CRSF arm bit directly.
        buttons = int(1 <= seconds < 1.2 or 8 <= seconds < 9) | (2 if seconds >= 9 else 0)
        raw = (raw_stick(-target.yaw), 32768, 0, round(target.throttle*65535),
               raw_stick(-target.pitch), raw_stick(target.roll), buttons, 65535)
        return self.consume(seconds, raw, phase)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slot", type=int, default=0)
    parser.add_argument("--seconds", type=float, default=2)
    parser.add_argument("--output", type=Path, help="new JSONL file below build/")
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("--seconds must be positive and finite")
    source = XboxPilot(slot=args.slot)
    output = None
    if args.output:
        dest = args.output.resolve()
        dest.relative_to(Path(__file__).resolve().parents[3]/"build")
        dest.parent.mkdir(parents=True, exist_ok=True)
        output = dest.open("x", encoding="utf-8")
    started, count, valid = time.monotonic(), 0, 0
    try:
        while (elapsed := time.monotonic()-started) < args.seconds:
            source(elapsed)
            row = source.last_reading
            count += 1
            valid += row["valid"]
            if output:
                output.write(json.dumps(row, separators=(",", ":"))+"\n")
            time.sleep(.02)
    finally:
        if output:
            output.close()
    print(json.dumps(dict(polls=count, valid=valid, last=source.last_reading)))
    return int(valid == 0)


if __name__ == "__main__":
    raise SystemExit(main())
