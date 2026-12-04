"""Host-side peripheral traffic and independent PWM observation for the Nexys fixture."""
import math
import struct
import time

from fixture_wire import BAUD, CLEAR, POLL, SAMPLE, read_response, request


def bmi_counts(acceleration, gyro):
    """Body FLU: specific force in m/s², angular velocity in rad/s."""
    scaled = [a * 2048 / 9.80665 for a in acceleration]
    scaled.extend(math.degrees(w) * 16.4 for w in gyro)
    return tuple(max(-32768, min(32767, round(value))) for value in scaled)


def elapsed_us(later, earlier):
    """Signed difference of two fixture tick values, for intervals below 2^31 us."""
    return ((later - earlier + (1 << 31)) & 0xffffffff) - (1 << 31)


class BoardLink:
    def __init__(self, port, wire_log):
        import serial
        self.port = serial.Serial(port, BAUD, timeout=.015, write_timeout=.5)
        self.log = wire_log
        self.port.reset_input_buffer()
        self.poll_id = 0

    def read(self, size):
        data = self.port.read(size)
        self.record(b"R", data)
        return data

    def record(self, direction, data):
        if data:
            self.log.write(struct.pack("<cQH", direction, time.monotonic_ns(), len(data)))
            self.log.write(data)

    def exchange(self, op, token, sample=(0,) * 6):
        packet = request(op, token, sample)
        self.record(b"W", packet)
        if self.port.write(packet) != len(packet):
            raise IOError("short write to J13")
        reply = read_response(self, token)
        if reply["errors"]:
            raise ValueError(f"fixture error flags 0x{reply['errors']:02x}")
        return reply

    def start(self):
        state = self.exchange(CLEAR, 0)
        if state["depth"]:
            raise ValueError("fixture queue was not cleared")
        self.count = state["spi_count"]
        self.previous_time = None

    def sample(self, sequence, counts):
        token = sequence & 0xffff
        expected = struct.pack("<6h", *counts)
        self.exchange(SAMPLE, token, counts)
        deadline = time.monotonic() + 1.5
        last = {}
        while time.monotonic() < deadline:
            self.poll_id = (self.poll_id + 1) & 0xffff
            last = self.exchange(POLL, self.poll_id)
            if not last["spi_seen"] or last["consumed"] != token:
                continue
            if last["spi_bytes"] != expected or last["spi_count"] != ((self.count + 1) & 0xffffffff):
                raise ValueError("the observed SPI burst disagrees with the external sample")
            # 128 SCLK periods of 750 ns. Chip select can include inter-byte
            # gaps. The upper bound is the request-to-DMA requirement itself.
            if not 95 <= elapsed_us(last["spi_end_us"], last["spi_start_us"]) < 150:
                raise ValueError("16-byte SPI chip-select duration outside expected limits")
            if last["oe_mask"] != 511 or last["valid_mask"] != 511:
                continue
            # Skip an entire 250 Hz PWM period following the SPI transaction.
            # The previous period can still be active while firmware publishes.
            if min(elapsed_us(rise, last["spi_end_us"]) for rise in last["rise_us"]) < 4100:
                continue
            if any(not 3998 <= us <= 4002 for us in last["period_us"]):
                raise ValueError(f"unexpected actuator period: {last['period_us']}")
            if any(not 999 <= us <= 2001 for us in last["width_us"]):
                raise ValueError(f"unexpected actuator width: {last['width_us']}")
            if any(elapsed_us(last["time_us"], rise + width) < 0
                   for rise, width in zip(last["rise_us"], last["width_us"])):
                raise ValueError("snapshot precedes the recorded falling edge")
            if self.previous_time is not None and elapsed_us(last["spi_start_us"], self.previous_time) <= 0:
                raise ValueError("SPI observation did not advance")
            self.count = last["spi_count"]
            self.previous_time = last["spi_start_us"]
            return dict(last, spi_bytes=last["spi_bytes"].hex())
        raise TimeoutError(f"missing causal SPI/PWM observation at sample {sequence}: {last}")

    def close(self):
        self.port.close()

    def check_input_loss(self, last, sequence):
        """Observe the firmware latch on the actual output enables after input stops."""
        token = sequence & 0xffff
        deadline = time.monotonic() + 3
        last_enabled = None
        while time.monotonic() < deadline:
            self.poll_id = (self.poll_id + 1) & 0xffff
            state = self.exchange(POLL, self.poll_id)
            age = elapsed_us(state["time_us"], last["spi_end_us"])
            if state["spi_count"] != last["spi_count"]:
                raise ValueError("MCU consumed unrequested sensor data during loss")
            if state["oe_mask"] == 0:
                break
            if state["oe_mask"] != 511:
                raise ValueError("partial output-disable during input loss")
            last_enabled = age
            time.sleep(.015)
        else:
            raise TimeoutError("PWM stayed enabled following input loss")
        if last_enabled is None or not (1_900_000 <= last_enabled < 2_050_000 and 2_000_000 <= age < 2_150_000):
            raise ValueError(f"unexpected loss cutoff bracket: {last_enabled}, {age}")
        self.exchange(SAMPLE, token, (0, 0, 2048, 0, 0, 0))
        time.sleep(.025)
        self.poll_id = (self.poll_id + 1) & 0xffff
        final = self.exchange(POLL, self.poll_id)
        if final["oe_mask"] or final["spi_count"] != last["spi_count"] or final["depth"] != 1:
            raise ValueError("post-cutoff sample failed to stay queued while outputs were disabled")
        return dict(last_enabled_us=last_enabled, first_disabled_us=age,
                    queued_token=token, final_time_us=final["time_us"])
