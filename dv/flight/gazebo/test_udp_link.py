import io
import socket
import unittest

import stream_wire as wire
from realtime import select_flight_endpoint
from stream_link import RAW_HEADER, StreamLink


class TransportMuxTest(unittest.TestCase):
    ETH_RELEASE = {"ethernet": {"board": "169.254.201.57", "udp_port": 45247}}
    UART_RELEASE = {"profile": "gazebo-reloadable-bmi270-crsf-pwm9"}

    def test_defaults_to_ethernet_when_release_supports_it(self):
        self.assertEqual(
            select_flight_endpoint(self.ETH_RELEASE, "COM3"),
            ("ethernet", "udp://169.254.201.57:45247"),
        )

    def test_explicit_uart_debug_path_on_ethernet_release(self):
        self.assertEqual(
            select_flight_endpoint(self.ETH_RELEASE, "COM3", transport="uart"),
            ("uart", "COM3"),
        )

    def test_legacy_release_falls_back_to_uart_and_rejects_ethernet(self):
        self.assertEqual(
            select_flight_endpoint(self.UART_RELEASE, "COM3"),
            ("uart", "COM3"),
        )
        with self.assertRaises(ValueError):
            select_flight_endpoint(self.UART_RELEASE, "COM3", transport="ethernet")

    def test_endpoint_mismatch_and_conflicting_flags_rejected(self):
        with self.assertRaises(ValueError):
            select_flight_endpoint(self.ETH_RELEASE, "COM3", ethernet="udp://169.254.201.99:45247")
        with self.assertRaises(ValueError):
            select_flight_endpoint(self.ETH_RELEASE, "COM3", transport="uart",
                                   ethernet="udp://169.254.201.57:45247")


class UdpCaptureTest(unittest.TestCase):
    def test_datagrams_and_failure_capture(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
            peer.bind(("127.0.0.2", 0))
            peer.settimeout(1)
            trace = io.BytesIO()
            with StreamLink(f"udp://127.0.0.2:{peer.getsockname()[1]}", trace, session=42) as link:
                request = wire.encode(wire.START, 42, 1)
                link.send(request)
                received, host = peer.recvfrom(256)
                self.assertEqual(received, request)
                status = wire.STATUS_BODY.pack(100, 7, 500, 0, 0, *([0] * 8))
                old = wire.encode(wire.STATUS_REPLY, 41, 1, status)
                current = wire.encode(wire.STATUS_REPLY, 42, 1, status)
                peer.sendto(old, host)
                peer.sendto(current, host)
                self.assertEqual(link.receive(1)["session"], 42)
                malformed = current[:-1]
                peer.sendto(malformed, host)
                with self.assertRaisesRegex(RuntimeError, "capture stopped"):
                    link.receive(1)
            trace.seek(0)
            saved = []
            while header := trace.read(RAW_HEADER.size):
                direction, _, size = RAW_HEADER.unpack(header)
                saved.append((direction, trace.read(size)))
            self.assertEqual(saved, [(b"W", request), (b"R", old), (b"R", current), (b"R", malformed)])


if __name__ == "__main__":
    unittest.main()
