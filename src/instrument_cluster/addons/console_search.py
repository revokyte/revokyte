"""Searching the network for the console a feed reads from.

Generic over the game: what to send and how to recognise an answer is the
feed's ``finder`` (see ``feeds.py``). This module owns what every search has in
common - the port it shares with the running feed, the thread it runs on, and
the decision which console is meant.

* :class:`ConsoleSearch` - one search in the background, for the setup screen.
* :class:`ConsoleWatch` - follows a saved console to a new address. Routers
  hand out addresses on loan, so the one saved at setup can stop working
  without anyone having changed anything.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from ..config import ConfigManager
from ..logger import Logger
from ..signals.signal_keys import SignalKey
from ..telemetry.mode import TelemetryMode
from .feeds import feed_by_id
from .installer import installed_feed_ip, set_installed_feed_ip, start_feed, stop_feed

if TYPE_CHECKING:
    from ..signals.signal_pipeline import SignalPipeline
    from ..telemetry.gt7_discovery import Discovery, FoundConsole
    from .feeds import ConsoleFinder, FeedDescriptor

LOGGER = Logger("console_search").get()

_POLL_S = 0.05
# A feed that was just told to stop may hold its port a moment longer.
_PORT_WAIT_S = 1.0

# A saved console silent this long may have moved. Also the pause between two
# searches.
QUIET_BEFORE_SEARCH_S = 10.0
_WATCH_DURATION_S = 3.0

# One search at a time: they all want the same port.
_port = threading.Lock()


def best_console(consoles: Iterable[FoundConsole]) -> FoundConsole | None:
    """The one to connect to: the first that runs the game, else the first
    that is awake, else the first found at all."""
    ranked = sorted(consoles, key=lambda c: (not c.in_game, c.standby))
    return ranked[0] if ranked else None


def moved_console(
    consoles: Iterable[FoundConsole], current: str
) -> FoundConsole | None:
    """Where the silent console at ``current`` went: a console running the game
    at another address, or None when ``current`` answered after all.

    One merely switched on is not taken - it may be another console in the
    house.
    """
    in_game = [c for c in consoles if c.in_game]
    if any(c.ip == current for c in in_game):
        return None
    return in_game[0] if in_game else None


def _run(discovery: Discovery, cancelled: threading.Event) -> list[FoundConsole]:
    while not discovery.done and not cancelled.is_set():
        discovery.poll(_POLL_S)
    return discovery.consoles


def _search(
    finder: ConsoleFinder,
    cancelled: threading.Event,
    pipeline: SignalPipeline | None,
    duration: float,
    before_resume: Callable[[list[FoundConsole]], None] | None = None,
) -> list[FoundConsole]:
    """Search with the feed's port in hand, and hand it back afterwards.

    Whoever holds the port is stopped only when it really is taken: the
    installed feed program on the appliance, the in-process reader on desktop.
    The program is started again here; the reader belongs to the main thread,
    which restarts it in ``SignalPipeline.sync_mode``.
    """
    with _port:
        stopped = False
        try:
            try:
                discovery = finder.open(duration=duration)
            except OSError:
                stopped = stop_feed()
                if pipeline is not None:
                    pipeline.pause_feed()
                discovery = _open_when_free(finder, duration)
            with discovery:
                consoles = _run(discovery, cancelled)
            if before_resume is not None and not cancelled.is_set():
                before_resume(consoles)
            return consoles
        finally:
            if stopped:
                start_feed()


def _open_when_free(finder: ConsoleFinder, duration: float) -> Discovery:
    deadline = time.monotonic() + _PORT_WAIT_S
    while True:
        try:
            return finder.open(duration=duration)
        except OSError as e:
            if time.monotonic() >= deadline:
                # Held by something else, e.g. a second copy of this app.
                # Device discovery still finds the console.
                LOGGER.warning("Searching without the game's port: %s", e)
                return finder.open(duration=duration, listen=False)
            time.sleep(_POLL_S)


class ConsoleSearch:
    """One search on a worker thread. Poll :attr:`done`, then read
    :attr:`found`."""

    def __init__(self, finder: ConsoleFinder, pipeline: SignalPipeline | None = None):
        self._finder = finder
        self._pipeline = pipeline
        self._cancelled = threading.Event()
        self._consoles: list[FoundConsole] = []
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    def _work(self) -> None:
        try:
            self._consoles = _search(
                self._finder, self._cancelled, self._pipeline, duration=8.0
            )
        except Exception:
            # Fail open: the address can still be typed.
            LOGGER.exception("Console search failed")

    @property
    def done(self) -> bool:
        return not self._thread.is_alive()

    @property
    def found(self) -> FoundConsole | None:
        return best_console(self._consoles) if self.done else None

    def cancel(self) -> None:
        """Stop, and return once the port is free and the feed runs again."""
        self._cancelled.set()
        self._thread.join(timeout=3.0)


class ConsoleWatch:
    """Looks for a saved console that has gone silent.

    Driven by the main loop; only while the dashboard shows, so it never
    rewrites an address someone is busy choosing.

    A silent console is usually just switched off or paused, and stopping the
    feed every few seconds over that would cost the first moments of the next
    lap. So it asks by device discovery first, which leaves the feed running,
    and takes the port only when the saved address does not answer while
    another console does.
    """

    def __init__(self, pipeline: SignalPipeline, state_manager):
        self._pipeline = pipeline
        self._state_manager = state_manager
        self._thread: threading.Thread | None = None
        self._cancelled = threading.Event()
        self._moved_to: str | None = None
        self._since_search = 0.0

    def update(self, signals: dict, dt: float) -> None:
        if self._thread is not None:
            if not self._on_dashboard():
                self._cancelled.set()
            if self._thread.is_alive():
                return
            self._thread = None
            self._since_search = 0.0
            self._finish()
            return

        self._since_search += dt
        age = signals.get(SignalKey.TELEMETRY_AGE_S) or 0.0
        if min(age, self._since_search) < QUIET_BEFORE_SEARCH_S:
            return
        if not self._on_dashboard():
            return
        self._since_search = 0.0  # also when there is nothing to search for
        cfg = ConfigManager.get_config()
        descriptor = feed_by_id(cfg.telemetry_feed)
        if descriptor is None or descriptor.finder is None:
            return
        if cfg.telemetry_mode == TelemetryMode.DIRECT.value:
            current = cfg.direct_host
        elif cfg.telemetry_mode == TelemetryMode.UDP.value:
            current = installed_feed_ip()
        else:
            return
        if current:
            self._start(descriptor, current)

    def _on_dashboard(self) -> bool:
        # The same duck-typed opt-in the "No Telemetry" pill goes by.
        state = self._state_manager.current_state
        return bool(getattr(state, "allows_system_alert", False))

    def _start(self, descriptor: FeedDescriptor, current: str) -> None:
        self._moved_to = None
        self._cancelled = threading.Event()
        self._thread = threading.Thread(
            target=self._work, args=(descriptor, current, self._cancelled), daemon=True
        )
        self._thread.start()

    def _work(
        self, descriptor: FeedDescriptor, current: str, cancelled: threading.Event
    ) -> None:
        try:
            finder = descriptor.finder
            with finder.open(duration=_WATCH_DURATION_S, listen=False) as discovery:
                while not discovery.done and not cancelled.is_set():
                    discovery.poll(_POLL_S)
                    if any(c.ip == current for c in discovery.consoles):
                        return
                if all(c.standby for c in discovery.consoles):
                    return

            def follow(consoles: list[FoundConsole]) -> None:
                moved = moved_console(consoles, current)
                if moved is None:
                    return
                if ConfigManager.get_config().telemetry_mode == TelemetryMode.UDP.value:
                    set_installed_feed_ip(descriptor, moved.ip)
                self._moved_to = moved.ip

            _search(finder, cancelled, self._pipeline, _WATCH_DURATION_S, follow)
            if self._moved_to:
                LOGGER.info("Console moved: %s -> %s", current, self._moved_to)
        except Exception:
            LOGGER.exception("Search for a silent console failed")

    def _finish(self) -> None:
        """The main thread's half: remember the address, resume the reader."""
        if not self._on_dashboard():
            # Someone is in the settings: their choice counts, and the
            # dashboard syncs the reader itself when it comes back.
            return
        if self._moved_to:
            mode = ConfigManager.get_config().telemetry_mode
            if mode == TelemetryMode.DIRECT.value:
                ConfigManager.set_direct_host(self._moved_to)
            ConfigManager.last_connected(self._moved_to)
        self._pipeline.sync_mode()
