"""Finds PlayStations on the local network, so picking Gran Turismo 7 needs no
typed console address. The Python twin of revokyte-core's ``gt7::Discovery``.

Two probes run side by side, both on broadcast:

* GT7's own heartbeat, sent to UDP 33739 from UDP 33740. The game answers with
  telemetry, so the source of a reply is a console *running GT7*. A reply only
  counts once it decrypts to a GT7 packet - an unrelated datagram on that port
  must not pass for a console.
* PlayStation device discovery (the Remote Play probe): ``SRCH`` to UDP 9302
  (PS5) and 987 (PS4). The console answers whether GT7 runs or not, even in
  rest mode, which it says in its reply.

UDP 33740 is also the running feed's port, so ``Discovery`` refuses to share
it (see :func:`_open_udp`); ``addons/console_search.py`` frees it first.

Standard library only: the appliance image ships neither ``granturismo`` nor a
Salsa20 implementation. Referenced only by the granturismo entry in
``addons/feeds.py``.
"""

from __future__ import annotations

import select
import socket
import struct
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass

HEARTBEAT = b"C"
HEARTBEAT_PORT = 33739
TELEMETRY_PORT = 33740
DDP_PORTS = (9302, 987)  # PS5, PS4
DDP_SEARCH = b"SRCH * HTTP/1.1\ndevice-discovery-protocol-version:00030010\n"

_KEY = struct.unpack("<8I", b"Simulator Interface Packet GT7 v")
_SIGMA = struct.unpack("<4I", b"expand 32-byte k")
_SEED_OFFSET = 0x40
_NONCE_MASK = 0xDEADBEEF
_MAGIC = b"0S7G"

# Salsa20's double round as (target, a, b, rotation) steps.
_STEPS = (
    (4, 0, 12, 7), (8, 4, 0, 9), (12, 8, 4, 13), (0, 12, 8, 18),
    (9, 5, 1, 7), (13, 9, 5, 9), (1, 13, 9, 13), (5, 1, 13, 18),
    (14, 10, 6, 7), (2, 14, 10, 9), (6, 2, 14, 13), (10, 6, 2, 18),
    (3, 15, 11, 7), (7, 3, 15, 9), (11, 7, 3, 13), (15, 11, 7, 18),
    (1, 0, 3, 7), (2, 1, 0, 9), (3, 2, 1, 13), (0, 3, 2, 18),
    (6, 5, 4, 7), (7, 6, 5, 9), (4, 7, 6, 13), (5, 4, 7, 18),
    (11, 10, 9, 7), (8, 11, 10, 9), (9, 8, 11, 13), (10, 9, 8, 18),
    (12, 15, 14, 7), (13, 12, 15, 9), (14, 13, 12, 13), (15, 14, 13, 18),
)  # fmt: skip


def is_gt7_datagram(datagram: bytes) -> bool:
    """Whether ``datagram`` is encrypted GT7 telemetry.

    The packet opens with a magic number, so the first word of the Salsa20
    keystream settles it - the rest need not be decrypted to know who sent it.
    """
    if len(datagram) < _SEED_OFFSET + 4:
        return False
    (seed,) = struct.unpack_from("<I", datagram, _SEED_OFFSET)
    state = [
        _SIGMA[0], *_KEY[:4], _SIGMA[1], seed ^ _NONCE_MASK, seed,
        0, 0, _SIGMA[2], *_KEY[4:], _SIGMA[3],
    ]  # fmt: skip
    x = list(state)
    for _ in range(10):
        for target, a, b, rotation in _STEPS:
            value = (x[a] + x[b]) & 0xFFFFFFFF
            x[target] ^= (value << rotation | value >> (32 - rotation)) & 0xFFFFFFFF
    (first,) = struct.unpack_from("<I", datagram)
    word = first ^ ((x[0] + state[0]) & 0xFFFFFFFF)
    return struct.pack("<I", word) == _MAGIC


@dataclass
class FoundConsole:
    ip: str
    in_game: bool = False  # the game itself answered: telemetry flows
    standby: bool = False  # in rest mode


def parse_ddp_reply(datagram: bytes) -> bool | None:
    """A device-discovery reply's state: True in rest mode, False when awake,
    None for a datagram that is no such reply."""
    status = datagram.split(b"\n", 1)[0].strip()
    if status.startswith(b"HTTP/1.1 620"):
        return True
    if status.startswith(b"HTTP/1.1 200"):
        return False
    return None


def broadcast_addresses() -> list[str]:
    """255.255.255.255 plus each interface's own broadcast address.

    The limited broadcast leaves through one interface only, so a device on
    Wi-Fi and cable would otherwise search just one of its networks. Windows
    offers no such lookup; there the limited one has to do.
    """
    found = ["255.255.255.255"]
    request = {"linux": 0x8919, "darwin": 0xC0206923}.get(sys.platform)
    if request is None:
        return found
    import fcntl

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for _, name in socket.if_nameindex():
            try:
                reply = fcntl.ioctl(sock, request, struct.pack("256s", name.encode()))
            except OSError:
                continue  # no IPv4 address, or no broadcast
            address = socket.inet_ntoa(reply[20:24])
            if address != "0.0.0.0" and address not in found:
                found.append(address)
    return found


def _open_udp(port: int) -> socket.socket:
    # Deliberately without SO_REUSEADDR/SO_REUSEPORT. The feed sets both, and
    # sharing the port would hand each console's replies to only one of the
    # two sockets: the bind has to fail instead while a feed is running.
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setblocking(False)
        sock.bind(("", port))
    except OSError:
        sock.close()
        raise
    return sock


class Discovery:
    """One search. The owner calls :meth:`poll` until :attr:`done`.

    With ``listen=False`` only device discovery runs. It needs no particular
    port, so a running feed is left alone - and says nothing about the game.

    Raises ``OSError`` when ``listen`` is set and UDP 33740 is taken.
    """

    RESEND_S = 1.0  # packets get lost: probe again
    SETTLE_S = 0.75  # once the game answered, wait for others this long

    def __init__(
        self,
        duration: float = 8.0,
        listen: bool = True,
        *,
        targets: Sequence[str] | None = None,
        heartbeat_port: int = HEARTBEAT_PORT,
        telemetry_port: int = TELEMETRY_PORT,
        ddp_ports: Sequence[int] = DDP_PORTS,
    ):
        self.consoles: list[FoundConsole] = []
        self._targets = list(broadcast_addresses() if targets is None else targets)
        self._heartbeat_port = heartbeat_port
        self._ddp_ports = tuple(ddp_ports)
        self._game = _open_udp(telemetry_port) if listen else None
        try:
            self._ddp = _open_udp(0)
        except OSError:
            self.close()
            raise
        self._next_probe = time.monotonic()
        self._deadline = self._next_probe + duration

    def close(self) -> None:
        for sock in (self._game, getattr(self, "_ddp", None)):
            if sock is not None:
                sock.close()

    def __enter__(self) -> "Discovery":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    @property
    def done(self) -> bool:
        return time.monotonic() >= self._deadline

    def poll(self, timeout: float) -> None:
        """Send the probes when due, then read what arrives within ``timeout``."""
        now = time.monotonic()
        if now >= self._next_probe:
            self._next_probe = now + self.RESEND_S
            self._send_probes()
        sockets = [s for s in (self._game, self._ddp) if s is not None]
        for sock in select.select(sockets, [], [], timeout)[0]:
            self._read(sock)

    def _send_probes(self) -> None:
        for target in self._targets:
            if self._game is not None:
                self._send(self._game, HEARTBEAT, target, self._heartbeat_port)
            for port in self._ddp_ports:
                self._send(self._ddp, DDP_SEARCH, target, port)

    @staticmethod
    def _send(sock: socket.socket, data: bytes, ip: str, port: int) -> None:
        try:
            sock.sendto(data, (ip, port))
        except OSError:
            pass  # that network is down; the next probe tries again

    def _read(self, sock: socket.socket) -> None:
        try:
            datagram, (ip, _port) = sock.recvfrom(4096)
        except OSError:
            return
        if sock is self._game:
            if not is_gt7_datagram(datagram):
                return
            if not any(c.in_game for c in self.consoles):
                self._deadline = min(self._deadline, time.monotonic() + self.SETTLE_S)
            self._entry(ip).in_game = True
            return
        standby = parse_ddp_reply(datagram)
        if standby is not None:
            self._entry(ip).standby = standby

    def _entry(self, ip: str) -> FoundConsole:
        for console in self.consoles:
            if console.ip == ip:
                return console
        self.consoles.append(FoundConsole(ip))
        return self.consoles[-1]
