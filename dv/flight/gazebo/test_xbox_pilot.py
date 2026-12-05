"""Run platform-independent controller regressions, optionally replay the physical 1708 capture."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import queue
import multiprocessing
from functools import partial
import threading
import time
import unittest
from unittest.mock import patch

from xbox_pilot import BackgroundXbox, JoyCaps, XboxPilot, XboxReplay, XINPUT, supported
from xbox_xinput import choose, Gamepad, State, Capabilities
import ctypes


def raw(x=32768, r=0, u=32768, v=32768, buttons=0):
    return (x,32768,0,r,u,v,buttons,65535)


class ScriptedDevice:
    profile = XINPUT
    identity = {"source": "process-test"}

    def __init__(self, buttons, slot):
        self.buttons = buttons

    def __call__(self):
        return (1,self.buttons.value,0,0,0,0,0,0)


class XboxTest(unittest.TestCase):
    def test_native_identity(self):
        path = r"\\?\HID#{00001124-0000-1000-8000-00805F9B34FB}&VID_045E&PID_02E0&IG_00#test"
        foreign = path.replace("02E0","1234")
        self.assertEqual(choose([path],[1]),path)
        for paths,slots in (([],[0]),([path],[]),([foreign],[0]),([path,foreign],[0]),([path],[0,1])):
            self.assertIsNone(choose(paths,slots))
        self.assertEqual([ctypes.sizeof(t) for t in (Gamepad,State,Capabilities)], [12,16,20])

    def test_native_controls_and_switch(self):
        source = XboxPilot(reader=lambda: None)
        def native(buttons=0,rt=0,lx=222,rx=2606,ry=-2001):
            return source.consume(0,(1,buttons,0,rt,lx,-3090,rx,ry),profile=XINPUT)[1]
        self.assertEqual(native().channels()[:5],(992,992,172,992,172))
        self.assertEqual(native(rt=255,lx=32767,rx=-32768,ry=32767).channels()[:5],
                         (172,1811,1811,172,172))
        self.assertFalse(native(0x100).armed)  # left shoulder is not A
        self.assertTrue(native(0x1000).armed)
        self.assertTrue(native(0x200).armed)   # right shoulder is not B
        self.assertFalse(native(0x2000).armed)
        source.consume(0,raw())
        self.assertTrue(source.consume(0,raw(buttons=1))[1].armed)
        self.assertFalse(native(0x1000).armed)  # held A over provider switch
        self.assertFalse(native().armed)
        self.assertTrue(native(0x1000).armed)
        self.assertFalse(source.consume(0,raw(buttons=1))[1].armed)
        self.assertIsNone(native(rt=256))

    def test_identity(self):
        caps = JoyCaps()
        caps.mid, caps.pid, caps.axes, caps.buttons = 0x045e, 0x02e0, 6, 10
        for name in "xyzruv":
            setattr(caps,name+"max",65535)
        self.assertTrue(supported(caps))
        for field in ("mid", "pid", "axes", "buttons", "umin"):
            prior = getattr(caps, field)
            setattr(caps, field, prior+1)
            self.assertFalse(supported(caps))
            setattr(caps, field, prior)

    def test_mapping(self):
        source = XboxPilot(reader=lambda: raw(x=65535, r=65535, u=0, v=65535))
        self.assertEqual(source(0)[1].channels()[:5], (1811,1811,1811,172,172))
        self.assertEqual(source.consume(0, raw(x=0, u=65535, v=0))[1].channels()[:5],
                         (172,172,172,1811,172))
        self.assertEqual(source.consume(0, raw(x=32989, u=34752, v=35428))[1].channels()[:5],
                         (992,992,172,992,172))

    def test_interlocks(self):
        reports = [
            (32767,)*6+(0,65535), raw(buttons=1), raw(), raw(r=4000, buttons=1),
            raw(buttons=1), raw(), raw(buttons=1), raw(buttons=3), raw(buttons=1),
            raw(), raw(buttons=1), None, raw(buttons=1), raw(buttons=1),
            raw(), raw(buttons=1), raw(buttons=2), raw(),
        ]
        journal = []
        source = XboxPilot(reader=iter(reports).__next__, record=journal.append)
        expected = [None,False,False,False,False,False,True,False,False,False,True,None,
                    False,False,False,True,False,False]
        for i, target in enumerate(expected):
            _, pilot = source(i*.02)
            self.assertEqual(None if pilot is None else pilot.armed, target, i)
        self.assertEqual(len(journal),len(reports))
        self.assertIsNone(journal[11]["channels"])

    def test_virtual_motion(self):
        peer = XboxReplay()
        rows = {i: peer(i/50) for i in range(500)}
        self.assertFalse(rows[49][1].armed)
        self.assertTrue(rows[52][1].armed)
        for start, ch in [(150,0),(200,1),(250,3)]:
            self.assertGreater(rows[start+1][1].channels()[ch],992)
            self.assertLess(rows[start+26][1].channels()[ch],992)
        self.assertEqual(rows[350],("receiver-loss",None))
        self.assertFalse(rows[400][1].armed)
        self.assertFalse(rows[499][1].armed)

    def test_stalled_reader_and_reconnect(self):
        samples = queue.Queue()
        waiting = threading.Event()
        calls = 0
        clock = [1_000_000_000]
        def read():
            nonlocal calls
            calls += 1
            if calls == 3:
                waiting.set()
            try:
                return samples.get(timeout=.3)
            except queue.Empty:
                return None
        read.identity = dict(vid=1118, pid=736, slot=0, axes=6, buttons=10)
        with BackgroundXbox(reader=read, clock=lambda: clock[0], period=.001) as source:
            def publish(value):
                prior = source.sample[0] if source.sample else 0
                samples.put(value)
                deadline = time.monotonic()+.15
                while (not source.sample or source.sample[0] <= prior) and time.monotonic()<deadline:
                    time.sleep(.001)
                self.assertGreater(source.sample[0], prior)
            publish(raw())
            self.assertFalse(source(0)[1].armed)
            publish(raw(buttons=1))
            self.assertTrue(source(.02)[1].armed)
            self.assertTrue(waiting.wait(.05))
            # The worker is blocked inside read(). The receiver can still return,
            # first with the last fresh state and then with silence at 40 ms.
            clock[0] += 30_000_000
            self.assertTrue(source(.05)[1].armed)
            clock[0] += 10_000_000
            self.assertEqual(source(.06), ("controller-lost", None))
            self.assertTrue(source.last_reading["expired"])
            self.assertEqual(source.last_reading["poll_age_ns"],40_000_000)
            self.assertEqual(source.last_reading["identity"],read.identity)
            publish(raw(buttons=1)) # stale read returns after deadline
            self.assertIsNone(source(.07)[1])
            publish(raw(buttons=1)) # successful new read of same held button
            self.assertFalse(source(.08)[1].armed)
            publish(raw())
            self.assertFalse(source(.10)[1].armed)
            publish(raw(buttons=1))
            self.assertTrue(source(.12)[1].armed)
            publish(raw(buttons=2)) # transient B between receiver ticks
            publish(raw(buttons=1))
            self.assertFalse(source(.14)[1].armed)
            self.assertEqual(source.last_reading["interlock_cut"]["raw"][6],2)
            samples.put(None)
        self.assertFalse(source.worker.is_alive())

    def test_polling_exceptions(self):
        def broken():
            raise OSError("simulated WinMM failure")
        with self.assertRaisesRegex(RuntimeError, "thread failed") as failure:
            with BackgroundXbox(reader=broken) as source:
                source.worker.join(.2)
                source(0)
        self.assertIsInstance(failure.exception.__cause__, OSError)

    def test_device_read_is_included_in_poll_period(self):
        # Deterministic reader latencies around the 5 ms requested period.
        now = 0.
        starts = []
        durations = iter((.002, .013, .003, .002))
        def sleep(seconds):
            nonlocal now
            now += seconds
        def read():
            starts.append(now)
            sleep(next(durations))
            if len(starts) == 4:
                source.stop.set()
            return raw()
        source = BackgroundXbox(reader=read, clock=lambda: round(now*1e9))
        with patch("xbox_pilot.time") as timer:
            timer.perf_counter.side_effect = lambda: now
            timer.sleep.side_effect = sleep
            source._poll()
        self.assertIsNone(source.failure)
        self.assertEqual([round(t*1000) for t in starts], [0,5,18,23])

    def test_process_keeps_intervening_disarm(self):
        buttons = multiprocessing.get_context("spawn").Value("i",0)
        with BackgroundXbox(device_factory=partial(ScriptedDevice,buttons),assisted=True) as pad:
            def publish(value):
                buttons.value = value
                deadline = time.monotonic()+5
                while time.monotonic()<deadline:
                    with pad.mailbox.get_lock():
                        data = pad.mailbox.get_obj().value
                    if data and json.loads(data)[4][1] == value:
                        return
                    time.sleep(.002)
                self.fail("device process did not publish the requested report")
            publish(0)
            self.assertFalse(pad(0)[1].armed)
            publish(0x1000)
            self.assertTrue(pad(.02)[1].armed)
            publish(0x2000)
            publish(0x1000)
            self.assertFalse(pad(.04)[1].armed)
            self.assertEqual(pad.last_reading["interlock_cut"]["raw"][1],0x2000)


def capture_check(path):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    source = XboxPilot(reader=lambda: None)
    samples = [source.consume(t, value if status == 0 else None)[1] for t, status, value in rows]
    if samples[0] is not None:
        raise ValueError("initial unreported axes accepted")
    active = [p for p in samples if p is not None]
    if not (any(p.throttle==1 for p in active) and any(p.throttle==0 for p in active)
            and any(p.roll==1 for p in active) and any(p.roll<0 for p in active)):
        raise ValueError("recorded right trigger and right stick did not span expected range")
    pressed = [i for i,(_, status, u) in enumerate(rows) if not status and u[6]&1]
    if not pressed or not all(i>0 and samples[i].armed and not samples[i-1].armed for i in pressed):
        raise ValueError("recorded A did not arm on its rising edge")
    if any(p.armed for p in samples[:pressed[0]] if p):
        raise ValueError("armed before recorded A press")
    return dict(status="passed", reports=len(rows), valid=len(active), a_press_s=rows[pressed[0]][0],
                roll_range=[min(p.roll for p in active),max(p.roll for p in active)],
                real_report_sha256=hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path)
    args = parser.parse_args()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(XboxTest)
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        sys.exit(1)
    if args.capture:
        print(json.dumps(capture_check(args.capture)))
