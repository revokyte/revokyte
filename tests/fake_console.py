"""A PlayStation on loopback, for the search tests."""

import socket
import threading

from instrument_cluster.telemetry.gt7_discovery import Discovery

# The start of a real encrypted GT7 packet; all a search looks at.
GT7_PACKET = bytes.fromhex(
    "4b6b44f8d811dd587dc6e015a380a47a8ab9e7b1c475f408c8f08e9aefde5707a2746e22"
    "12fa337a7bfad7a780d5990d710ad94984a59a57e4dd546effb85e2cdec0ad0bded7ff38"
)
AWAKE = b"HTTP/1.1 200 Ok\nhost-type:PS5\nhost-name:Test\n"
STANDBY = b"HTTP/1.1 620 Server Standby\nhost-type:PS5\n"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeConsole:
    """Answers the heartbeat with ``game`` and device discovery with ``ddp``;
    None stays silent. Its ports are its own, so a test meets neither a real
    console nor a running feed."""

    def __init__(self, game: bytes | None = None, ddp: bytes | None = None):
        self._replies = {}
        for name, reply in (("game", game), ("ddp", ddp)):
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(0.02)
            self._replies[name] = (sock, reply)
        self.telemetry_port = free_port()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            for sock, reply in self._replies.values():
                try:
                    _, sender = sock.recvfrom(512)
                except (TimeoutError, ConnectionError):
                    continue
                if reply is not None:
                    sock.sendto(reply, sender)

    def open(self, **options) -> Discovery:
        """A search that can only meet this console."""
        return Discovery(
            **options,
            targets=["127.0.0.1"],
            heartbeat_port=self._replies["game"][0].getsockname()[1],
            telemetry_port=self.telemetry_port,
            ddp_ports=[self._replies["ddp"][0].getsockname()[1]],
        )

    def close(self):
        self._stop.set()
        self._thread.join()
        for sock, _ in self._replies.values():
            sock.close()
