"""Render the console search screen to PNGs, one per panel size and phase.

Usage (from the repo root, venv active):

    python tools/preview_find_console.py OUT_DIR
"""

import os
import sys
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pygame  # noqa: E402

from instrument_cluster.peripherals import display  # noqa: E402
from instrument_cluster.ui.skins import active_skin  # noqa: E402
from instrument_cluster.ui.views.find_console_view import (  # noqa: E402
    FindConsoleContext,
    FindConsoleView,
)

PHASES = {
    "searching": lambda view: view.show_searching(3),
    "found": lambda view: view.show_result("PlayStation found: 192.168.178.123"),
    "nothing": lambda view: view.show_result("No PlayStation found"),
}


def main(out: Path) -> None:
    pygame.init()
    pygame.display.set_mode((1, 1))
    out.mkdir(parents=True, exist_ok=True)
    for name, profile in display._PROFILES.items():
        display._state.profile = profile
        size = active_skin().size
        for phase, show in PHASES.items():
            view = FindConsoleView()
            view.reset(FindConsoleContext("Gran Turismo 7", "PlayStation"))
            show(view)
            surface = pygame.Surface(size)
            background = pygame.Surface(size)
            background.fill(view.background_color)
            view.full_paint(surface, background)
            pygame.image.save(surface, out / f"{name}_{phase}.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
