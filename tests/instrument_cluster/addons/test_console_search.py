"""Who gives up the port for a search, who gets it back, and when a silent
console counts as moved."""

import socket
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from instrument_cluster.addons import console_search as module
from instrument_cluster.addons.console_search import (
    ConsoleSearch,
    ConsoleWatch,
    best_console,
    moved_console,
)
from instrument_cluster.addons.feeds import ConsoleFinder, feed_by_id
from instrument_cluster.config import ConfigManager
from instrument_cluster.signals.signal_keys import SignalKey
from instrument_cluster.telemetry.gt7_discovery import FoundConsole
from instrument_cluster.telemetry.mode import TelemetryMode

from fake_console import AWAKE, GT7_PACKET, STANDBY, FakeConsole


class _Feed:
    """The feed: holds the port until someone stops it."""

    def __init__(self, port):
        self.port = port
        self.log = []
        self.sock = None
        self.start()
        self.log.clear()

    def start(self):
        self.log.append("start")
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("", self.port))

    def stop(self):
        self.log.append("stop")
        self.sock.close()
        return True


class _Pipeline:
    def __init__(self):
        self.synced = 0
        self.paused = 0

    def pause_feed(self):
        self.paused += 1

    def sync_mode(self):
        self.synced += 1


@pytest.fixture(autouse=True)
def config(tmp_path):
    ConfigManager.set_path(tmp_path / "config.json")
    ConfigManager.reset()
    yield
    ConfigManager.reset()


@pytest.fixture
def setup(monkeypatch):
    """A console plus an installed feed that reads ``address``."""
    fakes = []

    def make(address="10.0.0.9", mode=TelemetryMode.UDP, **replies):
        fake = FakeConsole(**replies)
        feed = _Feed(fake.telemetry_port)
        fakes.append((fake, feed))
        env = {"ip": address}
        finder = ConsoleFinder("PlayStation", fake.open)
        descriptor = replace(feed_by_id("granturismo"), finder=finder)
        monkeypatch.setattr(module, "stop_feed", feed.stop)
        monkeypatch.setattr(module, "start_feed", feed.start)
        monkeypatch.setattr(module, "feed_by_id", lambda _id: descriptor)
        monkeypatch.setattr(module, "installed_feed_ip", lambda: env["ip"])
        monkeypatch.setattr(
            module, "set_installed_feed_ip", lambda _d, ip: env.update(ip=ip)
        )
        monkeypatch.setattr(module, "_WATCH_DURATION_S", 0.4)
        ConfigManager.set_telemetry_mode(mode)
        ConfigManager.set_direct_host(address)
        return SimpleNamespace(feed=feed, env=env, finder=finder)

    yield make
    for fake, feed in fakes:
        fake.close()
        feed.sock.close()


def _wait(search):
    deadline = time.monotonic() + 10
    while not search.done:
        assert time.monotonic() < deadline
        time.sleep(0.01)


# --------------------------------------------------------------------------
# which console is meant
# --------------------------------------------------------------------------
def test_the_running_game_wins_then_awake_then_anything():
    asleep = FoundConsole("10.0.0.1", standby=True)
    awake = FoundConsole("10.0.0.2")
    playing = FoundConsole("10.0.0.3", in_game=True)
    assert best_console([asleep, awake, playing]) is playing
    assert best_console([asleep, awake]) is awake
    assert best_console([asleep]) is asleep
    assert best_console([]) is None


def test_only_a_running_game_elsewhere_counts_as_moved():
    here = FoundConsole("10.0.0.1", in_game=True)
    there = FoundConsole("10.0.0.2", in_game=True)
    assert moved_console([there], "10.0.0.1") is there
    assert moved_console([there, here], "10.0.0.1") is None
    assert moved_console([FoundConsole("10.0.0.2")], "10.0.0.1") is None


# --------------------------------------------------------------------------
# the search of the setup screen
# --------------------------------------------------------------------------
def test_the_feed_gives_up_the_port_and_runs_again_afterwards(setup):
    made = setup(game=GT7_PACKET)
    search = ConsoleSearch(made.finder)
    _wait(search)

    assert search.found.ip == "127.0.0.1"
    assert made.feed.log == ["stop", "start"]


def test_a_free_port_leaves_everything_alone(setup):
    made = setup(game=GT7_PACKET)
    made.feed.sock.close()
    search = ConsoleSearch(made.finder)
    _wait(search)

    assert search.found.ip == "127.0.0.1"
    assert made.feed.log == []


def test_cancelling_returns_with_the_feed_running(setup):
    made = setup()
    search = ConsoleSearch(made.finder)
    time.sleep(0.1)
    search.cancel()

    assert search.done
    assert search.found is None
    assert made.feed.log == ["stop", "start"]


def test_a_port_someone_else_holds_still_finds_the_console(setup, monkeypatch):
    made = setup(ddp=AWAKE)
    monkeypatch.setattr(module, "stop_feed", lambda: False)
    monkeypatch.setattr(module, "_PORT_WAIT_S", 0.1)
    search = ConsoleSearch(
        replace(
            made.finder,
            open=lambda **o: made.finder.open(**{**o, "duration": 0.4}),
        )
    )
    _wait(search)
    assert search.found.ip == "127.0.0.1"


# --------------------------------------------------------------------------
# following a console to a new address
# --------------------------------------------------------------------------
QUIET = {SignalKey.TELEMETRY_AGE_S: 60.0}


def _watch(on_dashboard=True):
    dashboard = SimpleNamespace(allows_system_alert=on_dashboard)
    manager = SimpleNamespace(current_state=dashboard)
    pipeline = _Pipeline()
    return ConsoleWatch(pipeline, manager), pipeline, dashboard


def _one_search(watch, signals=QUIET):
    """Run the loop until the search it starts is over; False if none does."""
    watch.update(signals, module.QUIET_BEFORE_SEARCH_S)
    if watch._thread is None:
        return False
    deadline = time.monotonic() + 10
    while watch._thread is not None:
        assert time.monotonic() < deadline
        watch.update(signals, 0.016)
        time.sleep(0.01)
    return True


def test_the_installed_feed_follows_a_console_that_moved(setup):
    made = setup(game=GT7_PACKET, ddp=AWAKE)
    watch, pipeline, _ = _watch()

    assert _one_search(watch)

    assert made.env["ip"] == "127.0.0.1"
    assert made.feed.log == ["stop", "start"]
    assert ConfigManager.get_config().recent_connected == ["127.0.0.1"]
    assert pipeline.synced == 1


def test_the_in_process_reader_follows_too(setup, monkeypatch):
    made = setup(mode=TelemetryMode.DIRECT, game=GT7_PACKET, ddp=AWAKE)
    monkeypatch.setattr(module, "stop_feed", lambda: False)
    watch, pipeline, _ = _watch()
    pipeline.pause_feed = made.feed.stop

    assert _one_search(watch)

    assert ConfigManager.get_config().direct_host == "127.0.0.1"
    assert pipeline.synced == 1
    assert made.env["ip"] == "10.0.0.9"


@pytest.mark.parametrize(
    "case",
    [
        {"address": "127.0.0.1", "game": GT7_PACKET, "ddp": AWAKE},  # paused
        {},  # everything switched off
        {"ddp": STANDBY},  # another console, in rest mode
    ],
)
def test_the_feed_is_not_touched_without_a_reason(setup, case):
    made = setup(**case)
    watch, _, _ = _watch()

    assert _one_search(watch)

    assert made.feed.log == []
    assert made.env["ip"] == case.get("address", "10.0.0.9")


def test_another_console_without_the_game_is_not_a_move(setup):
    made = setup(ddp=AWAKE)
    watch, _, _ = _watch()

    assert _one_search(watch)

    assert made.env["ip"] == "10.0.0.9"
    assert made.feed.log == ["stop", "start"]


def test_searches_only_after_ten_silent_seconds_on_the_dashboard(setup):
    setup()
    watch, _, _ = _watch()
    assert not _one_search(watch, {SignalKey.TELEMETRY_AGE_S: 9.0})
    assert not _one_search(watch, {})
    assert _one_search(watch)
    watch.update(QUIET, 1.0)
    assert watch._thread is None, "the next search waits as long again"

    assert not _one_search(_watch(on_dashboard=False)[0])


@pytest.mark.parametrize("setting", ["demo", "feed without a finder", "no address"])
def test_nothing_to_search_for(setup, monkeypatch, setting):
    made = setup()
    if setting == "demo":
        ConfigManager.set_telemetry_mode(TelemetryMode.DEMO)
    elif setting == "no address":
        made.env["ip"] = ""
    else:
        monkeypatch.setattr(module, "feed_by_id", lambda _id: feed_by_id("acc"))
    assert not _one_search(_watch()[0])


def test_opening_the_settings_ends_the_search_and_keeps_the_choice(setup):
    made = setup(mode=TelemetryMode.DIRECT, ddp=AWAKE, game=GT7_PACKET)
    watch, pipeline, state = _watch()
    watch.update(QUIET, module.QUIET_BEFORE_SEARCH_S)
    state.allows_system_alert = False
    deadline = time.monotonic() + 10
    while watch._thread is not None:
        assert time.monotonic() < deadline
        watch.update(QUIET, 0.016)
        time.sleep(0.01)

    assert ConfigManager.get_config().direct_host == "10.0.0.9"
    assert pipeline.synced == 0, "the dashboard syncs when it comes back"
    assert made.feed.log in ([], ["stop", "start"])
