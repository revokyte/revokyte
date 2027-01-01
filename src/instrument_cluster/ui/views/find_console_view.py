from __future__ import annotations

from dataclasses import dataclass

from pygame.sprite import LayeredDirty

from ...ui.colors import Color
from ...ui.events import (
    BUTTON_BACK_PRESSED,
    BUTTON_BACK_RELEASED,
    FIND_CONSOLE_MANUAL_PRESSED,
    FIND_CONSOLE_MANUAL_RELEASED,
)
from ...ui.icons import Icon
from ...ui.skins import active_skin
from ...ui.utils import FontFamily, load_font_px
from ...ui.widgets.base.button import Button, ButtonEvents, ButtonGroup
from ...ui.widgets.base.label import Label
from .base import View
from .header import corner_button, header_line, header_title


@dataclass(frozen=True)
class FindConsoleContext:
    """What FindConsoleView rebinds on every entry."""

    title: str = ""
    device: str = "console"


class FindConsoleView(View):
    """One sentence saying how the search goes, and a way around it.

    Wears the setup rows' font and the IP screen's button size, so a skin
    restyles it along with its neighbours.
    """

    def __init__(self):
        self.ui_layer = LayeredDirty()
        self.background_color = Color.BLACK.rgb()

        skin = active_skin()
        setup, numpad = skin.setup, skin.numpad
        self._center_x = skin.width // 2
        top = skin.header.line_y
        height = skin.height - top
        self._status_y = top + height * 2 // 5

        self.title_label = header_title("")
        self.horizontal_line = header_line()
        self.status_label = Label(
            text="",
            font=load_font_px(
                setup.row_font_size, FontFamily[setup.row_font_family]
            ),
            color=Color[setup.row_text_color].rgb(),
            pos=(self._center_x, self._status_y),
            center=False,
        )
        width, button_height = numpad.recent_dims
        self.manual_button = Button(
            rect=(
                self._center_x - width // 2,
                top + height * 3 // 5,
                width,
                button_height,
            ),
            text="Enter IP",
            text_visible=True,
            font=load_font_px(numpad.key_font, FontFamily[numpad.key_font_family]),
            antialias=True,
            events=ButtonEvents(
                pressed=FIND_CONSOLE_MANUAL_PRESSED,
                released=FIND_CONSOLE_MANUAL_RELEASED,
            ),
        )
        self.back_button = corner_button(
            icon=Icon.CLOSE.glyph(),
            events=ButtonEvents(
                pressed=BUTTON_BACK_PRESSED,
                released=BUTTON_BACK_RELEASED,
            ),
        )
        self.buttons = ButtonGroup()
        self.buttons.add(self.manual_button, self.back_button)
        self.ui_layer.add(
            self.title_label, self.status_label, *self.buttons.sprites()
        )

    def reset(self, ctx=None) -> None:
        ctx = ctx or FindConsoleContext()
        self._searching = f"Searching for your {ctx.device}"
        self.title_label.set_text(ctx.title)
        self.manual_button.visible = 1
        self.show_searching(0)
        self.release_presses(self.ui_layer)

    def show_searching(self, dots: int) -> None:
        """The dots tell that the search is alive. They grow to the right of
        the sentence, which stays centred as if they were not there."""
        self._show(self._searching, "." * dots)

    def show_result(self, text: str) -> None:
        self.manual_button.visible = 0
        self._show(text)

    def _show(self, sentence: str, tail: str = "") -> None:
        if self.status_label.text == sentence + tail:
            return
        width, height = self.status_label.font.size(sentence)
        self.status_label.set_text(sentence + tail)
        self.status_label.rect.topleft = (
            self._center_x - width // 2,
            self._status_y - height // 2,
        )

    def draw_static_elements(self, background_surface):
        self.horizontal_line.draw(background_surface)

    def update(self, dt):
        self.ui_layer.update(dt)

    def draw(self, surface, background):
        self.ui_layer.clear(surface, background)
        return self.ui_layer.draw(surface)

    def full_paint(self, surface, background):
        if background:
            self.draw_static_elements(background)
            surface.blit(background, (0, 0))

        for sprite in self.ui_layer.sprites():
            sprite.dirty = 1

        self.ui_layer.clear(surface, background)
        self.ui_layer.draw(surface)

    def handle_event(self, event) -> bool:
        self.buttons.handle_event(event)
        return False
