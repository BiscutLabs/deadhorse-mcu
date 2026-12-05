"""Full-duplex J13 transport. The reader timestamps and saves unsolicited pin captures."""
import queue
import secrets
import struct
import sys
import threading
import time

import stream_wire as wire


RAW_HEADER = struct.Struct("<cQH")


def observation(packet):
    kind, payload = packet["kind"], packet["payload"]
    row = dict(seq=packet["seq"], session=packet["session"])
    if kind == 0x81:
        names = ("time_us", "capabilities", "rate", "depth", "flags", "ticks", "released",
                 "consumed", "missed", "unread", "bad_frames", "tx_dropped", "rc_seen")
        row.update(kind="status", **dict(zip(names, wire.STATUS_BODY.unpack(payload), strict=True)))
    elif kind == 0x82:
        start, span, body, depth = wire.SPI_BODY.unpack(payload)
        row.update(kind="spi", start_us=start, duration_us=span, axes=struct.unpack("<6h", body),
                   depth=depth)
    elif kind == 0x83:
        rise, consumed, enable, valid = wire.PWM_HEAD.unpack_from(payload)
        pins = list(wire.PWM_CHANNEL.iter_unpack(payload[wire.PWM_HEAD.size:]))
        if len(pins) != 9 or (enable | valid) > 511:
            raise ValueError("invalid PWM capture")
        row.update(kind="pwm", rise_us=rise, consumed=consumed, oe_mask=enable, valid_mask=valid,
                   width_us=[p[0] for p in pins], period_us=[p[1] for p in pins],
                   rise_skew_us=[p[2] for p in pins])
    elif kind == 0x84:
        start, = struct.unpack_from("<I", payload)
        frame = payload[4:]
        row.update(kind="rc", start_us=start, frame=frame.hex())
    elif kind == wire.FLASH_REPLY:
        command,status,held,reserved,next_block,checksum = wire.FLASH_BODY.unpack_from(payload)
        data = payload[wire.FLASH_BODY.size:]
        if held not in (0,1) or reserved or next_block>4096:
            raise ValueError("invalid loader response")
        if command not in (wire.FLASH_INFO,wire.FLASH_BEGIN,wire.FLASH_WRITE,wire.FLASH_READ,
                           wire.FLASH_BOOT,wire.FLASH_IDENT):
            raise ValueError("unknown loader response command")
        carries_data = command in (wire.FLASH_READ,wire.FLASH_IDENT)
        if (data and (status or not carries_data)) or (carries_data and not status and len(data)!=16):
            raise ValueError("invalid loader response data length")
        row.update(kind="flash", command=command, status=status, holding_reset=bool(held),
                   next_block=next_block, checksum=checksum, data=data.hex())
    else:
        raise ValueError(f"unknown J13 observation type {kind:#x}")
    return row


class StreamLink:
    def __init__(self, port, log, session=None, acquire_session=False):
        self.port_name = port
        self.log = log
        self.session = session or secrets.randbelow(65535) + 1
        self.acquire_session = acquire_session
        self.events = queue.SimpleQueue()
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.last_pilot_seq = 0

    def __enter__(self):
        self.datagrams = self.port_name.startswith("udp://")
        if self.datagrams:
            from udp_link import UdpPort
            self.port = UdpPort(self.port_name)
        elif sys.platform == "win32":
            from ftdi_uart import FtdiUart
            self.port = FtdiUart(self.port_name, wire.BAUD)
        else:
            import serial
            self.port = serial.Serial(self.port_name, wire.BAUD, timeout=.02, write_timeout=.1)
        try:
            if not self.datagrams:
                self.port.reset_input_buffer()
            self.reader = threading.Thread(target=self._read, name="fixture-capture", daemon=True)
            self.reader.start()
        except BaseException:
            self.port.close()
            raise
        return self

    def _record(self, direction, data):
        with self.lock:
            stamp = time.perf_counter_ns()
            self.log.write(RAW_HEADER.pack(direction, stamp, len(data)) + data)
            return stamp

    def _read(self):
        decoder = wire.StreamDecoder(self.session if self.acquire_session else None)
        try:
            while not self.done.is_set():
                if self.datagrams:
                    data = self.port.read_datagram()
                else:
                    available = self.port.in_waiting
                    if not available and sys.platform == "win32":
                        # A pending synchronous D2XX read can serialize writes on this handle.
                        time.sleep(.0005)
                        continue
                    data = self.port.read(min(8192, max(1, available)))
                if data or (self.datagrams and data is not None):
                    stamp = self._record(b"R", data)
                    if self.datagrams:
                        self.port.validate(data)
                    for packet in decoder.feed(data):
                        if packet["session"] == self.session:
                            self.events.put(dict(observation(packet), host_ns=stamp))
        except Exception as exc:
            self.events.put(exc)

    def send(self, packet):
        if packet[2] == wire.PILOT:
            self.last_pilot_seq = wire.HEADER.unpack_from(packet, 2)[3]
        stamp = self._record(b"W", packet)
        if self.port.write(packet) != len(packet):
            raise IOError("short write to the Nexys")
        return stamp

    def receive(self, timeout=0):
        try:
            event = self.events.get(timeout=timeout)
        except queue.Empty:
            return None
        if isinstance(event, Exception):
            raise RuntimeError("fixture capture stopped") from event
        return event

    def __exit__(self, exc_type, exc, traceback):
        self.done.set()
        self.reader.join(timeout=1)
        self.port.close()
        if self.reader.is_alive():
            raise RuntimeError("J13 reader did not exit")
