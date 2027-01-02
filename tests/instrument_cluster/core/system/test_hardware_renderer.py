import pygame
import pytest

pytest.importorskip("OpenGL.GL", exc_type=ImportError)

from instrument_cluster.core.system import hardware_renderer
from instrument_cluster.peripherals.display import Display


class _Opened(Exception):
    """Far enough: the shaders need a real GPU."""


@pytest.fixture
def calls(monkeypatch):
    def stop(self):
        raise _Opened

    monkeypatch.setattr(hardware_renderer.HardwareRenderer, "_compile_shaders", stop)
    return []


def test_the_panel_paces_the_app(monkeypatch, calls):
    monkeypatch.setattr(
        pygame.display, "set_mode", lambda size, flags, vsync=0: calls.append(vsync)
    )
    with pytest.raises(_Opened):
        hardware_renderer.HardwareRenderer((720, 1280), (1280, 720))
    assert calls == [1]


def test_a_display_that_cannot_pace_still_shows_a_picture(monkeypatch, calls):
    def set_mode(size, flags, vsync=0):
        calls.append(vsync)
        if vsync:
            raise pygame.error("regular vsync for OpenGL not available")

    monkeypatch.setattr(pygame.display, "set_mode", set_mode)
    with pytest.raises(_Opened):
        hardware_renderer.HardwareRenderer((720, 1280), (1280, 720))
    assert calls == [1, 0]


@pytest.mark.parametrize("paced, shown", [(True, 1), (False, 0)])
def test_the_panel_paces_also_when_nothing_changed(paced, shown):
    class Renderer:
        uploads = shows = 0

        def render(self, surface):
            self.uploads += 1

        def show(self):
            self.shows += 1

    display = Display.__new__(Display)
    display.surface, display._gpu_renderer = None, Renderer()
    display._gpu_renderer.paced = paced
    display.present([])
    assert (display._gpu_renderer.uploads, display._gpu_renderer.shows) == (0, shown)
