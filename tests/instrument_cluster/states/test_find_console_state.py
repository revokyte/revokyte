"""Choosing Gran Turismo 7 searches for the console instead of asking."""

from dataclasses import replace

import pygame
import pytest

from instrument_cluster.addons.feeds import feed_by_id, telemetry_choices
from instrument_cluster.config import ConfigManager
from instrument_cluster.states import find_console_state as module
from instrument_cluster.states.enter_ip_state import EnterIPState
from instrument_cluster.states.find_console_state import FindConsoleState
from instrument_cluster.states.install_state import InstallState
from instrument_cluster.states.setup_state import SetupState
from instrument_cluster.telemetry.gt7_discovery import FoundConsole
from instrument_cluster.telemetry.mode import TelemetryMode
from instrument_cluster.ui.events import (
    BUTTON_BACK_RELEASED,
    FIND_CONSOLE_MANUAL_RELEASED,
)


class _FakeStateManager:
    def __init__(self):
        self.changed_to = None
        self.popped = False

    def change_state(self, state):
        self.changed_to = state

    def pop_state(self):
        self.popped = True


class _FakeSearch:
    def __init__(self, _finder, _pipeline=None):
        self.done = False
        self.found = None
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    ConfigManager.set_path(tmp_path / "config.json")
    ConfigManager.reset()
    monkeypatch.setattr(module, "ConsoleSearch", _FakeSearch)
    yield
    ConfigManager.reset()


@pytest.fixture
def state():
    state = FindConsoleState(_FakeStateManager(), feed_by_id("granturismo"))
    state.enter(pygame.Surface((1280, 720)))
    yield state
    state.exit()


def _finish(state, found):
    state._search.found = found
    state._search.done = True
    state.update(0.016)


@pytest.mark.parametrize(
    "feed_id, expected", [("granturismo", FindConsoleState), ("plain", EnterIPState)]
)
def test_only_a_feed_with_a_finder_searches(monkeypatch, feed_id, expected):
    plain = replace(feed_by_id("granturismo"), id="plain", finder=None)
    monkeypatch.setattr(
        "instrument_cluster.addons.feeds.feed_by_id",
        lambda i: plain if i == "plain" else feed_by_id(i),
    )
    manager = _FakeStateManager()
    choice = next(c for c in telemetry_choices() if c.feed_id == "granturismo")
    SetupState(manager).on_telemetry_selected(replace(choice, feed_id=feed_id))
    assert isinstance(manager.changed_to, expected)


def test_the_dots_grow_while_the_sentence_stays_put(state):
    label = state.view.status_label
    assert label.text == "Searching for your PlayStation"
    assert abs(label.rect.centerx - 640) <= 1
    left = label.rect.left
    state.update(1.0)
    assert label.text == "Searching for your PlayStation.."
    assert label.rect.left == left


def test_a_console_found_is_installed_for_on_the_appliance(state, monkeypatch):
    monkeypatch.setattr(
        "instrument_cluster.states.enter_ip_state.is_raspberry_pi", lambda: True
    )
    _finish(state, FoundConsole("192.168.1.50"))
    assert state.view.status_label.text == "PlayStation found: 192.168.1.50"
    assert state.state_manager.changed_to is None, "the outcome can be read first"

    state.update(2.0)

    installed = state.state_manager.changed_to
    assert isinstance(installed, InstallState)
    assert installed.ip == "192.168.1.50"
    assert ConfigManager.get_config().recent_connected == ["192.168.1.50"]


def test_a_console_found_is_read_directly_on_desktop(state, monkeypatch):
    monkeypatch.setattr(
        "instrument_cluster.states.enter_ip_state.is_raspberry_pi", lambda: False
    )
    _finish(state, FoundConsole("192.168.1.50"))
    state.update(2.0)

    assert state.state_manager.popped
    cfg = ConfigManager.get_config()
    assert cfg.telemetry_mode == TelemetryMode.DIRECT.value
    assert cfg.direct_host == "192.168.1.50"


def test_without_an_answer_the_address_can_be_typed(state):
    ConfigManager.last_connected("192.168.1.7")
    _finish(state, None)
    assert state.view.status_label.text == "No PlayStation found"
    assert abs(state.view.status_label.rect.centerx - 640) <= 1
    state.update(2.0)

    typed = state.state_manager.changed_to
    assert isinstance(typed, EnterIPState)
    assert typed._recent_connected == ["192.168.1.7"]


@pytest.mark.parametrize(
    "event, expected",
    [(FIND_CONSOLE_MANUAL_RELEASED, EnterIPState), (BUTTON_BACK_RELEASED, SetupState)],
)
def test_the_search_can_be_left(state, event, expected):
    state.handle_event(pygame.event.Event(event))
    assert isinstance(state.state_manager.changed_to, expected)
    state.exit()
    assert state._search.cancelled


def test_a_second_visit_starts_fresh(state):
    _finish(state, None)
    state.view.reset(state.view_context())
    assert state.view.status_label.text == "Searching for your PlayStation"
    assert state.view.manual_button.visible
