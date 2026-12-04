"""Streaming J13 protocol, little endian, one physical Nexys link per session."""
import binascii
import struct

BAUD = 921600
MAGIC = b"D2"
START, GO, STOP, STATUS, IMU, PILOT = range(1, 7)
STATUS_REPLY, SPI_READ, PWM_FRAME, RC_READ = range(0x81, 0x85)
FLASH_INFO, FLASH_BEGIN, FLASH_WRITE, FLASH_READ, FLASH_BOOT, FLASH_IDENT = range(0x10,0x16)
FLASH_REPLY = 0x85
FLASH_BODY = struct.Struct("<BBBBII")
HEADER = struct.Struct("<BBHI")
STATUS_BODY = struct.Struct("<IHHHHIIIIIIII")
SPI_BODY = struct.Struct("<IH12sB")
PWM_HEAD = struct.Struct("<IIHH")
PWM_CHANNEL = struct.Struct("<HHb")
RC_BODY = struct.Struct("<I26s")
SIZES = {START: 0, GO: 0, STOP: 0, STATUS: 0, IMU: 20, PILOT: 26,
         FLASH_INFO: 0, FLASH_BEGIN: 0, FLASH_WRITE: 16, FLASH_READ: 0, FLASH_BOOT: 4, FLASH_IDENT: 0,
         STATUS_REPLY: STATUS_BODY.size, SPI_READ: SPI_BODY.size,
         PWM_FRAME: PWM_HEAD.size + 9 * PWM_CHANNEL.size, RC_READ: RC_BODY.size}


def valid_size(kind, length):
    if kind == FLASH_REPLY:
        return length in (FLASH_BODY.size,FLASH_BODY.size+16)
    if kind == PILOT:
        return 4 <= length <= 26
    if kind == RC_READ:
        return 8 <= length <= 30
    return SIZES.get(kind) == length


def encode(kind, session, seq, payload=b""):
    if session == 0 or not valid_size(kind, len(payload)):
        raise ValueError("wrong streaming session, packet type or payload length")
    body = HEADER.pack(kind, len(payload), session, seq) + payload
    return MAGIC + body + struct.pack("<H", binascii.crc_hqx(body, 0xffff))


def imu(session, seq, sim_tick, pwm_seq, counts):
    return encode(IMU, session, seq, struct.pack("<II6h", sim_tick, pwm_seq, *counts))


def pilot(session, seq, raw26):
    return encode(PILOT, session, seq, bytes(raw26))


class StreamDecoder:
    """Accept arbitrary serial chunks. A corrupt complete packet fails the run."""
    def __init__(self, acquire_session=None):
        self.buffer = bytearray()
        self.acquire_session = acquire_session
        self.preamble_bytes = 0

    def acquire(self):
        # A crashed previous host may leave an unrelated PWM frame mid-flight.
        # Only the requested session's CRC-valid START status establishes framing.
        while True:
            pos = self.buffer.find(MAGIC)
            if pos < 0:
                pos = len(self.buffer)-int(self.buffer.endswith(MAGIC[:1]))
            self.preamble_bytes += pos
            del self.buffer[:pos]
            if len(self.buffer)<10:
                return False
            kind,length,session,_ = HEADER.unpack_from(self.buffer,2)
            if kind==STATUS_REPLY and session==self.acquire_session and length==STATUS_BODY.size:
                if len(self.buffer)<length+12:
                    return False
                actual, = struct.unpack_from("<H",self.buffer,length+10)
                if actual!=binascii.crc_hqx(self.buffer[2:length+10],0xffff):
                    raise ValueError("loader acquisition status CRC")
                self.acquire_session = None
                return True
            del self.buffer[:2]
            self.preamble_bytes += 2

    def feed(self, data):
        self.buffer.extend(data)
        if self.acquire_session is not None and not self.acquire():
            return []
        out = []
        while len(self.buffer) >= 2:
            if self.buffer[:2] != MAGIC:
                raise ValueError("lost streaming fixture framing")
            if len(self.buffer) < 10:
                break
            kind, length, session, seq = HEADER.unpack_from(self.buffer, 2)
            if not valid_size(kind, length) or not session:
                raise ValueError("invalid streaming fixture header")
            size = length + 12
            if len(self.buffer) < size:
                break
            packet = bytes(self.buffer[:size])
            del self.buffer[:size]
            if struct.unpack_from("<H", packet, size - 2)[0] != binascii.crc_hqx(packet[2:-2], 0xffff):
                raise ValueError("streaming fixture CRC")
            out.append(dict(kind=kind, session=session, seq=seq, payload=packet[10:-2]))
        return out
