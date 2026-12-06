"""Independent 1708 report decoding and physical UART-to-PWM enable checks."""
from bisect import bisect_left, bisect_right
import math
import re

WINMM = "winmm-xbox-1708-bt"
XINPUT = "xinput-xbox-1708-bt"


def check(condition, text):
    if not condition:
        raise ValueError(text)


def channel(v):
    return 992 + round(v * (819 if v >= 0 else 820))


def axis(raw):
    value = (2*raw - 65535)/65535
    return math.copysign(max(0., abs(value) - .1)/.9, value)


def signed_xinput(n):
    value = n / (32768 if n < 0 else 32767)
    return math.copysign(max(0.,abs(value)-.1)/.9,value)

def valid_raw(raw, profile=WINMM):
    if profile == XINPUT:
        bounds = ((0,0xffffffff),(0,65535),(0,255),(0,255),*((-32768,32767),)*4)
        return isinstance(raw,list) and len(raw)==8 and all(
            type(n) is int and lo<=n<=hi for n,(lo,hi) in zip(raw,bounds))
    return (isinstance(raw,list) and len(raw)==8 and all(type(n) is int and 0<=n<=65535 for n in raw)
            and raw[6]<=1023 and raw[:6]!=[32767]*6)

def disarm(raw, profile):
    return bool(raw[1] & 0x2010 if profile==XINPUT else raw[6]&0x82)


def menu(raw, profile):
    return valid_raw(raw, profile) and bool(raw[1] & 0x0010 if profile==XINPUT else raw[6]&0x80)


def demands(raw, profile):
    if profile == XINPUT:
        _, buttons, _, trigger, lx, _, rx, ry=raw
        return [signed_xinput(rx),signed_xinput(ry),2*trigger/255-1,-signed_xinput(lx)],bool(buttons&0x1000),trigger<=10
    lx, _, _, trigger, ry, rx, buttons, _=raw
    return [axis(rx),-axis(ry),2*trigger/65535-1,-axis(lx)],bool(buttons&1),100*trigger<=4*65535


class XboxReports:
    """Decode original report bytes/fields, independently of the live mapper."""
    def __init__(self, source, button_events=False, bumper_yaw=False, acro=False):
        check(source in ("xbox", "xbox-assisted", "xbox-vtol", "xbox-replay"), "unknown Xbox source")
        self.live = source != "xbox-replay"
        self.assisted = source in ("xbox-assisted", "xbox-vtol")
        self.vtol = source == "xbox-vtol"
        self.button_events = button_events
        self.bumper_yaw = bumper_yaw
        self.acro = acro
        self.previous_y, self.forward_requested = None, False
        self.slot = None
        self.previous_a = None
        self.previous_low = False
        self.armed = False
        self.pending = None
        self.last_poll = 0
        self.frames = 0
        self.shutdown = False
        self.sample = None
        self.cut = None
        self.previous_x = None
        self.hold_requested = False
        self.reset_ticks = 0

    def identity(self, raw, ident, profile):
        if raw is None: return
        shape=[5,16] if profile==XINPUT else [6,10]
        check(isinstance(ident,dict) and
              [ident.get(k) for k in ("vid","pid","axes","buttons")] == [0x045e,0x02e0,*shape]
              and type(ident.get("slot")) is int and 0 <= ident["slot"] < 16,
              "missing or wrong physical Xbox identity")
        if profile==XINPUT:
            path=ident.get("raw_path","")
            check(isinstance(path,str) and path.casefold().startswith("\\\\?\\hid#") and
                  re.search(r"&VID_045E&PID_02E0&IG_00#",path,re.I) and
                  (ident.get("type"),ident.get("subtype"))==(1,1) and
                  ident.get("winmm_slot")==ident["slot"] and type(ident.get("xinput_slot")) is int
                  and 0<=ident["xinput_slot"]<=3, "invalid physical XInput controller binding")
        if self.slot is None: self.slot=ident["slot"]
        check(ident["slot"]==self.slot,"physical probe slot changed")

    def background(self, reading):
        """Verify acquisition age, repeated snapshots and latched loss/B events."""
        max_age = 40_000_000
        seq,raw,ident,profile = reading["poll_seq"],reading["raw"],reading["identity"],reading["profile"]
        start,end = reading["poll_started_ns"],reading["poll_finished_ns"]
        read = reading["read_ns"]
        check(type(seq) is int and seq>=0 and read==reading["host_ns"] and reading["max_age_ns"]==max_age,
              "invalid WinMM acquisition sequence, timestamp or age policy")
        if seq==0:
            check(start is end is raw is ident is reading["interlock_cut"] is None,
                  "unexpected data before the first device poll")
            age=None
        else:
            check(type(start) is int and type(end) is int and 0<start<=end<=read,
                  "WinMM sample completed outside the observation interval")
            self.identity(raw,ident,profile)
            age=read-start
        expired=age is None or age>=max_age
        check(reading["poll_age_ns"]==age and reading["expired"] is expired,
              "stale WinMM sample or incorrect reported age")
        snapshot=(seq,start,end,raw,ident,profile)
        previous=self.sample
        if previous is not None:
            check(seq>=previous[0] and (snapshot==previous if seq==previous[0]
                  else previous[0]==0 or start>=previous[2]), "WinMM snapshot regressed or changed at the same sequence")
        self.sample=snapshot
        cut=reading["interlock_cut"]
        old=self.cut
        if cut is None:
            check(old is None,"WinMM interlock evidence disappeared")
        else:
            c,a,b,prior=cut["seq"],cut["started_ns"],cut["finished_ns"],cut["previous_started_ns"]
            current=cut["profile"]
            preceding=cut["previous_profile"]
            check(type(c) is int and 0<c<=seq and type(a) is int and type(b) is int and 0<a<=b<=end and
                  current in (WINMM,XINPUT) and
                  ((c==1 and prior is None and preceding is None) or
                   (c>1 and type(prior) is int and 0<prior<=a and preceding in (WINMM,XINPUT))),
                  "invalid WinMM interlock timing or sequence")
            changed = prior is not None and (current!=preceding or cut["identity"]!=cut["previous_identity"])
            check(not valid_raw(cut["raw"],current) or disarm(cut["raw"],current) or b-a>=max_age or
                  changed or (prior is not None and b-prior>=max_age), "controller interlock lacks button, loss, identity or timing evidence")
            self.identity(cut["raw"],cut["identity"],current)
            if old!=cut:
                check((old is None or c>old["seq"]) and (previous is None or c>previous[0]),
                      "WinMM interlock changed retroactively")
                if previous and previous[0] and c==previous[0]+1:
                    check((prior,cut["previous_identity"],preceding)==(previous[1],previous[4],previous[5]),
                          "controller interlock disagrees with the preceding observed device report")
            if c==seq:
                check((a,b,cut["raw"],cut["identity"],current)==snapshot[1:], "controller interlock disagrees with latest report")
            else:
                check(b<=start,"WinMM interlock overlaps a newer poll")
        if previous and previous[0] and previous[4:]!=snapshot[4:]:
            check(cut is not None and cut!=old, "missing controller identity/profile switch interlock")
        if seq and (not valid_raw(raw,profile) or disarm(raw,profile) or end-start>=max_age or
                    (previous and previous[0] and seq==previous[0]+1 and end-previous[1]>=max_age)):
            check(cut is not None and cut["seq"]==seq, "required WinMM interlock is missing")
        if expired or cut!=old:
            self.previous_a=None
            self.armed=self.previous_low=False
            self.previous_y, self.forward_requested = None, False
            if not expired and cut and menu(cut["raw"], cut["profile"]):
                self.reset_ticks = 10
            else:
                self.reset_ticks = 0
        self.cut=cut
        return expired

    def poll(self, row):
        reading = row["reading"]
        check(not self.shutdown and self.pending is None, "unconsumed valid controller report")
        profile=reading["profile"]
        check(reading["source"] == ("xbox-input" if self.live else "xbox-replay") and
              profile in ((WINMM,XINPUT) if self.live else (WINMM,)), "recorded controller source or profile differs")
        stamp = reading["host_ns"]
        end = row["poll_end_ns"] if self.live else row.get("poll_end_ns",stamp)
        check(self.last_poll < row["host_ns"] <= stamp <= end and reading["flight_s"] == row["flight_s"],
              "invalid controller poll timestamps")
        self.last_poll = end
        raw, ident = reading["raw"], reading["identity"]
        if self.live:
            expired=self.background(reading)
        else:
            check(ident is None and "poll_seq" not in reading and "interlock_cut" not in reading,
                  "virtual controller has physical acquisition evidence")
            expired=False
        valid = valid_raw(raw,profile) and not expired and (not self.assisted or profile == XINPUT)
        check(valid is reading["valid"], "raw controller validity mismatch")
        if not valid:
            self.previous_x, self.hold_requested = None, False
            self.previous_y, self.forward_requested = None, False
            self.armed = self.previous_low = False
            self.previous_a = None
            self.reset_ticks = 0
            check(row["next_radio_seq"] is None and reading["channels"] is None,
                  "controller loss produced receiver channels")
            if self.live: check(reading["phase"]=="controller-lost", "invalid physical loss label")
            return
        # Low throttle + a newly pressed A after a preceding low, disarmed
        # report. B wins even if both buttons change in the same report.
        if self.assisted:
            _,buttons,lt,rt,lx,ly,rx,_=raw
            # XInput reports separate triggers; WinMM cannot be used to qualify this arming gesture.
            a = bool(buttons & 0x1000)
            low = lt <= 10 and rt <= 10
            yaw_axis = float(bool(buttons & 0x0100)) - float(bool(buttons & 0x0200)) if self.bumper_yaw else -signed_xinput(rx)
            sticks = [signed_xinput(lx), signed_xinput(ly), -1, yaw_axis]
            vertical = ((rt if rt > 10 else 0) - (lt if lt > 10 else 0)) / 255
        else:
            sticks,a,low=demands(raw,profile)
        was_armed = self.armed
        menu_pressed = menu(raw, profile)
        if menu_pressed:
            self.reset_ticks = 10
        elif self.reset_ticks > 0:
            self.reset_ticks -= 1
        if disarm(raw,profile) or self.reset_ticks > 0: self.armed = False
        elif a and self.previous_a is False and low and self.previous_low: self.armed = True
        self.previous_a, self.previous_low = a, low and not self.armed
        channels = list(map(channel,sticks))+[1811 if self.armed else 172]+[992]*11
        if self.assisted:
            channels[5:7] = [1811,channel(vertical)]
            if self.vtol:
                if self.button_events:
                    channels[5] = 1680 if self.acro else 1760
                y = bool(raw[1] & 0x8000)
                if not self.armed:
                    self.forward_requested = False
                elif was_armed and self.previous_y is False and y:
                    self.forward_requested = not self.forward_requested
                self.previous_y = y
                channels[2] = 1811 if self.forward_requested else 172
            if not self.armed and self.reset_ticks > 0:
                channels[5] = 300
        else:
            x = bool(raw[1] & 0x4000) if profile == XINPUT else bool(raw[6] & 4)
            if not self.armed:
                self.previous_x, self.hold_requested = None, False
            if self.armed and x and self.previous_x is False:
                self.hold_requested = not self.hold_requested
            self.previous_x = x
            vertical = signed_xinput(raw[5]) if profile == XINPUT else -axis(raw[1])
            self.altitude_controls = [1811 if self.hold_requested else 172, channel(vertical)]
        check(channels == reading["channels"] and row["next_radio_seq"] == self.frames+1,
              "raw controller axes/buttons differ from derived channels or radio sequence")
        if self.live:
            check(reading["phase"]==("armed" if self.armed else "disarmed"), "physical arm phase mismatch")
        self.pending = (channels, reading["phase"], end)

    def sent(self, seq, channels, phase, stamp, pressure=None, gnss=None):
        check(not self.shutdown, "receiver frame after shutdown")
        if phase == "shutdown":
            check(self.pending is None and seq==self.frames+1 and channels == [992,992,172,992,172]+[992]*11,
                  "shutdown CRSF frame did not request neutral/disarmed")
            self.shutdown = True
            return
        check(self.pending is not None and self.frames+1==seq, "receiver frame without a valid controller report")
        expected, label, acquired = self.pending
        if self.assisted:
            check(pressure is not None and gnss is not None, "missing assisted sensor reconstruction")
            expected = expected[:7] + pressure + gnss
        elif pressure is not None:
            expected = expected[:5] + self.altitude_controls + pressure + expected[11:]
        check(expected==channels and label==phase and acquired<=stamp, "raw controller report and radio frame differ")
        if self.live:
            check(stamp-self.sample[1]<40_000_000,"WinMM sample expired before receiver transmission")
        self.pending = None
        self.frames += 1

    def finish(self):
        check(self.frames and self.pending is None and self.shutdown, "incomplete Xbox acquisition/shutdown")


class XboxOutputs:
    """Score the pin timestamps after both asynchronous event streams are decoded."""
    uart_us = 620  # ceil(26 bytes x 10 bits / 420 kbaud), start through final stop bit
    disarm_us = 6000  # 2 ms scheduled update + 4 ms PWM frame
    loss_us = 120000

    def __init__(self, initial_us):
        self.initial = initial_us
        self.radio = []
        self.pwm = []

    def relative(self, stamp):
        # Sessions are limited to one hour, shorter than the 32-bit period.
        return (stamp-self.initial)&0xffffffff

    def receiver(self, stamp, channels):
        self.radio.append((self.relative(stamp), channels[2], channels[4]))

    def pins(self, stamp, mask):
        self.pwm.append((self.relative(stamp), mask))

    def finish(self):
        check(self.pwm and self.radio, "no PWM or receiver pin observations")
        windows = []
        armed = None
        low = False
        prev = None
        for start, throttle, switch in self.radio:
            complete = start+self.uart_us
            check(prev is None or start>prev, "physical receiver time regressed")
            if prev is not None and start-prev >= 100000:
                if armed is not None:
                    windows.append((armed,prev+self.uart_us,prev+self.loss_us,"receiver loss"))
                armed,low = None,False
            if switch < 600:
                if armed is not None:
                    windows.append((armed,complete,complete+self.disarm_us,"disarm"))
                armed,low = None,throttle<=240
            elif switch > 1400:
                if armed is None and low and throttle<=240: armed=complete
                low=False
            prev=start
        if armed is not None:
            windows.append((armed,prev+self.uart_us,prev+self.loss_us,"receiver loss"))
        starts=[w[0] for w in windows]
        observed = {}
        disabled = []
        for at,mask in self.pwm:
            if mask:
                idx=bisect_right(starts,at)-1
                check(idx>=0 and at<windows[idx][2], "physical OE outside eligible receiver arm interval")
                observed[idx]=max(observed.get(idx,at),at)
            else:
                disabled.append(at)
        disabled.sort()
        cutoffs=[]
        for idx in sorted(observed):
            _,request,limit,why=windows[idx]
            i=bisect_left(disabled,request)
            check(i<len(disabled) and disabled[i]<=limit, f"no physical zero-OE capture within {why} deadline")
            check(observed[idx]<disabled[i], f"physical OE reappeared after {why} cutoff")
            cutoffs.append(dict(reason=why,latency_us=disabled[i]-request))
        start,throttle,switch=self.radio[-1]
        check((throttle,switch)==(172,172), "final physical receiver frame did not disarm")
        i=bisect_left(disabled,start+self.uart_us)
        check(i<len(disabled), "no physical zero-OE frame after final UART disarm")
        return dict(eligible_arm_intervals=len(windows),observed_arm_intervals=len(observed),cutoffs=cutoffs,
                    shutdown_rc_us=(self.initial+start)&0xffffffff,
                    shutdown_zero_oe_us=(self.initial+disabled[i])&0xffffffff)
