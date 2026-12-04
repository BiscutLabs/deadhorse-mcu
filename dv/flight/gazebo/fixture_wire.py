"""Nexys J13 HIL fixture protocol, little endian, CRC-16/CCITT-FALSE.

One command in flight. SAMPLE queues a single BMI270 register image, POLL
reads a snapshot without consuming data, CLEAR starts a fresh fixture session.
The serial port should have a finite read timeout and no flow control.
"""
import binascii
import struct
import time

SYNC = b"DH"
BAUD = 921600
SAMPLE, POLL, CLEAR = 1, 2, 3
REQUEST = struct.Struct("<BH6h")
HEADER = struct.Struct("<BHBBHIIII12sHH")
CHANNEL = struct.Struct("<IHH")
BODY_BYTES = HEADER.size + 9 * CHANNEL.size
ERR_CRC, ERR_RX, ERR_QUEUE, ERR_BUSY, ERR_SPI = 1, 2, 4, 8, 16
SEEN_SPI = 32


def request(kind, token, sample=(0, 0, 0, 0, 0, 0)):
    if kind not in (SAMPLE, POLL, CLEAR):
        raise ValueError("unknown HIL command")
    body = REQUEST.pack(kind, token, *sample)
    return SYNC + body + struct.pack("<H", binascii.crc_hqx(body, 0xffff))


def decode(packet):
    if len(packet) != 4 + BODY_BYTES or packet[:2] != SYNC:
        raise ValueError("wrong snapshot length or framing")
    body = packet[2:-2]
    if struct.unpack("<H", packet[-2:])[0] != binascii.crc_hqx(body, 0xffff):
        raise ValueError("snapshot CRC")
    op, token, flags, depth, consumed, now, started, ended, count, wire, oe, valid = HEADER.unpack_from(body)
    if op != 0x81 or depth > 2 or (oe | valid) > 511 or flags & 0xc0:
        raise ValueError("invalid fixture identity or status")
    pulses = list(CHANNEL.iter_unpack(body[HEADER.size:]))
    return dict(token=token, errors=flags & 31, spi_seen=bool(flags & SEEN_SPI),
                depth=depth, consumed=consumed, time_us=now, spi_start_us=started,
                spi_end_us=ended, spi_count=count, spi_bytes=wire, oe_mask=oe,
                valid_mask=valid, rise_us=[p[0] for p in pulses],
                width_us=[p[1] for p in pulses], period_us=[p[2] for p in pulses])


def read_response(port, token, timeout=1.0):
    """Resynchronize on magic, then require exact length, CRC and request token."""
    end = time.monotonic() + timeout
    buf = bytearray()
    size = 4 + BODY_BYTES
    while time.monotonic() < end:
        buf.extend(port.read(max(1, size-len(buf))))
        at = buf.find(SYNC)
        if at < 0:
            del buf[:len(buf)-(buf[-1:] == SYNC[:1])]
            continue
        del buf[:at]
        if len(buf) < size:
            continue
        result = decode(buf[:size])
        if result["token"] != token:
            raise ValueError("stale fixture response token")
        return result
    raise TimeoutError("HIL response incomplete")
