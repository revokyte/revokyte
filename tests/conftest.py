import os

# run pygame in headless mode
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

from instrument_cluster import features

# Compile time flags act on import, so they are set before anything else is
# loaded. CI runs the tests three times: with the flags as configured, and with
# TEST_FEATURES=on and TEST_FEATURES=off for all of them.
if _test_features := os.environ.get("TEST_FEATURES"):
    _all = {"on": True, "off": False}[_test_features]
    for _name in [n for n in vars(features) if n.startswith(("CT_", "RT_"))]:
        setattr(features, _name, _all)

import pygame
import pytest


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "needs(flag): skip unless this feature flag is on"
    )


def pytest_collection_modifyitems(items):
    for item in items:
        for marker in item.iter_markers("needs"):
            if not getattr(features, marker.args[0]):
                item.add_marker(pytest.mark.skip(reason=f"{marker.args[0]} is off"))


@pytest.fixture(scope="session", autouse=True)
def pygame_session():
    pygame.init()
    pygame.display.init()
    # minimal dummy window; required for some font/rendering code paths
    pygame.display.set_mode((1, 1))
    yield
    pygame.quit()


@pytest.fixture
def force_profile():
    """Context manager fixture forcing a display profile for a test.

    Usage::

        def test_x(force_profile):
            with force_profile("waveshare_5"):
                ...  # active_profile()/active_skin() resolve to the 5" panel

    Restores the previous profile (usually the lazy dev default) on exit, so
    profile-dependent construction in other tests is unaffected.
    """
    from contextlib import contextmanager

    from instrument_cluster.peripherals import display

    @contextmanager
    def _force(name: str):
        previous = display._state.profile
        display._state.profile = display._PROFILES[name]
        try:
            yield display._state.profile
        finally:
            display._state.profile = previous

    return _force


@pytest.fixture(autouse=True)
def reset_config_manager():
    """Reset ConfigManager's cached singleton before every test.

    ConfigManager._config is a class-level cache that persists across tests,
    causing ordering-dependent failures when one test writes a mode change
    that bleeds into the next.
    """
    from instrument_cluster.config import ConfigManager
    ConfigManager.reset()
    yield
    ConfigManager.reset()


@pytest.fixture(autouse=True)
def reset_view_registry():
    """Drop every pooled view before and after each test.

    Views resolve active_skin() at construction, so a view cached from a test
    that used the force_profile fixture would hand the wrong panel geometry to
    the next test. Same reasoning as reset_config_manager above.
    """
    from instrument_cluster.ui.views.registry import views

    views.clear()
    yield
    views.clear()
