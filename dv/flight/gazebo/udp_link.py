"""Connected, single-peer IPv4 UDP port for the external Nexys fixture."""
import ipaddress
import socket
from urllib.parse import urlsplit

import stream_wire as wire


class UdpPort:
    def __init__(self, endpoint):
        url = urlsplit(endpoint)
        if url.scheme != "udp" or url.path or url.query or url.fragment or url.username:
            raise ValueError("expected udp://BOARD_IPV4:PORT")
        peer = str(ipaddress.IPv4Address(url.hostname))
        if not url.port:
            raise ValueError("expected a nonzero fixture UDP port")
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # LiteEth sends observations to the PC on the same service port.
            # Bind only the interface Windows/Linux routes to this board.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
                route.connect((peer, url.port))
                local = route.getsockname()[0]
            self.sock.bind((local, url.port))
            self.sock.connect((peer, url.port))
            self.sock.settimeout(.02)
            self.settings = dict(driver="UDP", peer=peer, local=local, port=url.port)
        except BaseException:
            self.sock.close()
            raise

    def read_datagram(self):
        try:
            return self.sock.recv(65535)
        except socket.timeout:
            return None

    @staticmethod
    def validate(data):
        decoder = wire.StreamDecoder()
        if len(decoder.feed(data)) != 1 or decoder.buffer:
            raise ValueError("expected one complete fixture frame per UDP datagram")

    def write(self, data):
        return self.sock.send(data)

    def close(self):
        self.sock.close()
