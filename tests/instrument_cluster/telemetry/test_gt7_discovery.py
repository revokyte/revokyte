import socket
import time

import pytest

from instrument_cluster.telemetry.gt7_discovery import (
    broadcast_addresses,
    is_gt7_datagram,
    parse_ddp_reply,
)

from fake_console import AWAKE, GT7_PACKET, STANDBY, FakeConsole


@pytest.fixture
def console():
    made = []

    def make(**replies):
        made.append(FakeConsole(**replies))
        return made[-1]

    yield make
    for fake in made:
        fake.close()


def _run(discovery):
    with discovery:
        while not discovery.done:
            discovery.poll(0.02)
    return discovery.consoles


def test_recognises_a_real_packet_and_nothing_else():
    assert is_gt7_datagram(GT7_PACKET)
    assert not is_gt7_datagram(GT7_PACKET[:67])
    assert not is_gt7_datagram(b"\x5a" * 368)
    assert not is_gt7_datagram(b"")


def test_reads_the_state_from_a_discovery_reply():
    assert parse_ddp_reply(AWAKE) is False
    assert parse_ddp_reply(STANDBY) is True
    assert parse_ddp_reply(b"HTTP/1.1 620 Server Standby\r\nhost-type:PS4\r\n") is True
    assert parse_ddp_reply(b"SRCH * HTTP/1.1\n") is None
    assert parse_ddp_reply(b"HTTP/1.1 404 Not Found\n") is None


def test_the_running_game_ends_the_search_early(console):
    started = time.monotonic()
    consoles = _run(console(game=GT7_PACKET).open(duration=5.0))

    assert [(c.ip, c.in_game) for c in consoles] == [("127.0.0.1", True)]
    assert time.monotonic() - started < 3.0


def test_a_console_in_rest_mode_is_found_without_the_game(console):
    consoles = _run(console(ddp=STANDBY).open(duration=0.4))

    assert [(c.ip, c.in_game, c.standby) for c in consoles] == [
        ("127.0.0.1", False, True)
    ]


def test_an_unrelated_datagram_on_the_game_port_is_no_console(console):
    assert _run(console(game=b"\x5a" * 368).open(duration=0.4)) == []


def test_refuses_to_share_the_port_with_a_running_feed(console):
    """The feed sets both reuse options; a second socket on the port would
    get only part of the replies."""
    fake = console()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as feed:
        feed.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            feed.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        feed.bind(("", fake.telemetry_port))

        with pytest.raises(OSError):
            fake.open(duration=0.1)
        fake.open(duration=0.1, listen=False).close()


def test_searches_every_network():
    addresses = broadcast_addresses()
    assert addresses[0] == "255.255.255.255"
    assert len(set(addresses)) == len(addresses)
    for address in addresses:
        socket.inet_aton(address)
