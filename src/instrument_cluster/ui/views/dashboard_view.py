from pygame.sprite import LayeredDirty

from ... import features
from ...config import ConfigManager
from ...core.plugin_system.plugin_layout import LayoutContext
from ...ui.colors import Color
from ...ui.events import (
    BUTTON_SETUP_LONGPRESSED,
    BUTTON_SETUP_PRESSED,
    BUTTON_SETUP_RELEASED,
)
from ...ui.icons import Icon
from ...ui.skins import active_skin
from ...ui.utils import FontFamily, load_font_px, srect
from ...ui.widgets.base.button import Button, ButtonEvents
from ...ui.widgets.slot_dots_widget import SlotDotsWidget
from ...ui.widgets.slot_name_widget import SlotNameWidget
from .base import View

if features.CT_STATUS_LIGHTS:
    from ...ui.widgets.status_lights_widget import StatusLightsWidget


class DashboardView(View):
    """The dashboard's chrome and compositor.

    The telemetry gauges themselves are plugins (see ``core/sdk.py`` and
    ``src/instrument_cluster/plugins/``); their sprites are linked into
    ``plugin_layer`` by ``DashboardState``. The view owns only the system
    chrome: the Setup button (``ui_layer``) and the optional bezel LED
    strips (``widget_layer``).

    Draw order: widget_layer (chrome) → plugin_layer (gauges) → ui_layer
    (Setup button on top). ``plugin_layer`` is drawn and
    cleared here but never group-updated — plugins pump their own widgets'
    ``update(bus, dt)`` from the main loop, which avoids the signature
    clash with ``ui_layer.update(dt)``.
    """

    def __init__(self):
        self.ui_layer = LayeredDirty()
        self.widget_layer = LayeredDirty()
        # Gauge plugins render here, between the chrome layers.
        self.plugin_layer = LayeredDirty()

        # Neutral at build; bound by reset() on every entry and resume.
        # Construction may not read /data — a build() failure has to mean the
        # image is defective, which is what the OTA health marker asserts.
        self.status_lights_enabled = False
        self._apply_shifts()

        # (count, active) of the slot page indicator; kept here so a chrome
        # rebuild (status-lights toggle) restores the dots' state.
        self._slot_pages = (1, 0)
        # Active slot name, kept for the same reason: the label is rebuilt
        # with the footer (it anchors to the shifting track column).
        self._slot_name = ""
        # Places of the two that a design moves, see set_button_rects().
        self._button_rects: dict[str, list[int]] = {}

        self._init_ui_elements()
        self._init_widgets()

        # Slot page indicator (default + synced custom slots); hidden while
        # only one page exists. Lives in ui_layer — drawn last, so it
        # overlays custom-layout gauges and survives the plugin layer's
        # first-draw background blit. Created once: it is layout-independent
        # and must not duplicate on the status-lights chrome rebuild.
        self.slot_dots = SlotDotsWidget()
        self.slot_dots.set_state(*self._slot_pages)
        self.ui_layer.add(self.slot_dots)

        self.background_color = Color.BLACK.rgb()

    def _apply_shifts(self):
        # The bezel status LEDs are optional (Setup toggle). With them off
        # no strip is reserved and both widget columns return to the
        # strip-less layout (shifts 0). Gauge plugins derive their shifts
        # from the same LayoutContext (see DashboardState.on_resume).
        layout = LayoutContext(status_lights=self.status_lights_enabled)
        self._SHIFT_L = layout.shift_l
        self._SHIFT_R = layout.shift_r

        # Rect of the Track widget (a plugin, but the footer buttons still
        # align to its left edge), in the skin's native px.
        skin = active_skin().dashboard
        x, y, w, h = skin.track_rect
        self._TRACK_RECT = (x + self._SHIFT_L, y, w, h)
        # Left edge of the track widget; the footer buttons align to it.
        self._COLUMN_LEFT = self._TRACK_RECT[0] - self._TRACK_RECT[2] // 2

    def reset(self, ctx=None) -> None:
        """Bind the chrome to config. Reflows only when the value actually
        changed (set_status_lights early-returns otherwise), so the ordinary
        entry allocates nothing."""
        if features.CT_STATUS_LIGHTS:
            self.set_status_lights(ConfigManager.get_config().status_lights)

    if features.CT_STATUS_LIGHTS:

        def set_status_lights(self, enabled: bool) -> None:
            """Reflow the chrome for the status-lights toggle without discarding
            the view - plugin sprites in plugin_layer/ui_layer are preserved
            (gauge plugins reflow themselves via PluginManager.relayout)."""
            if enabled == self.status_lights_enabled:
                return
            self.status_lights_enabled = enabled
            self._apply_shifts()

            # widget_layer holds only view-owned sprites → safe to rebuild.
            self.widget_layer.empty()
            self._rebuild_ui_elements()
            self._init_widgets()  # rebuilds the chrome incl. the LED strips

    def set_button_rects(self, rects: dict[str, list[int]]) -> None:
        """Move ``setup`` and ``page_name``, given in design coordinates. One
        that is missing goes to its place from the skin."""
        if rects == self._button_rects:
            return
        self._button_rects = rects
        self._rebuild_ui_elements()

    def _rebuild_ui_elements(self) -> None:
        # Both share ui_layer with the page dots and external plugin sprites,
        # so only they are dropped, not the whole layer.
        self.ui_layer.remove(self.setup_button, self.slot_name)
        self._init_ui_elements()

    def _init_ui_elements(self):
        skin = active_skin()
        d = skin.dashboard
        self._init_slot_name(skin)

        rect = (self._COLUMN_LEFT, d.footer_y, d.setup_button_w, d.button_h)
        scale = 1.0
        if "setup" in self._button_rects:
            # The content grows and shrinks with the button.
            _, _, standard_w, standard_h = rect
            rect = srect(*self._button_rects["setup"])
            scale = min(rect[2] / standard_w, rect[3] / standard_h)
        font_px = round(d.setup_button_font * scale)
        icon_px = round(d.setup_button_icon * scale)
        self.setup_button = Button(
            rect=rect,
            text="Setup",
            text_color=Color.WHITE.rgb(),
            border_color=Color[d.setup_button_border_color].rgb(),
            border_width=d.setup_button_border_width,
            border_radius=d.setup_button_border_radius,
            text_gap=0,
            text_visible=True,
            text_position="top",
            events=ButtonEvents(
                pressed=BUTTON_SETUP_PRESSED,
                released=BUTTON_SETUP_RELEASED,
                long_pressed=BUTTON_SETUP_LONGPRESSED,
            ),
            font=load_font_px(font_px, FontFamily[d.setup_button_font_family]),
            antialias=True,
            icon=Icon.SETTINGS_GEAR.glyph(),
            icon_color=Color.WHITE.rgb(),
            icon_size=icon_px,
            icon_font=load_font_px(icon_px, FontFamily.MATERIAL_SYMBOLS),
            icon_position="center",
            icon_gap=0,
            content_align="center",
            padding=(0, round(d.setup_button_pad_top * scale), 0, 0),
            icon_cell_width=icon_px,
        )
        # After the slot name, so that nothing covers the way to the settings.
        self.ui_layer.add(self.setup_button)

    def _init_slot_name(self, skin) -> None:
        d = skin.dashboard
        # Slot name label: fills the footer from just right of the Setup
        # button to the track column's right edge (its right edge == the
        # Track widget's right edge).
        track_right = self._COLUMN_LEFT + self._TRACK_RECT[2]
        name_left = self._COLUMN_LEFT + d.slot_name_left_inset
        rect = (name_left, d.footer_y, track_right - name_left, d.button_h)
        scale = 1.0
        if "page_name" in self._button_rects:
            rect = srect(*self._button_rects["page_name"])
            # The width counts when it is the smaller one: the name shrinks to
            # fit by itself, the header does not.
            scale = min(rect[2:]) / d.button_h
        self.slot_name = SlotNameWidget(
            rect=rect,
            font_value_size=round(d.fonts.slot_name * scale),
            font_value_family=FontFamily[d.fonts.slot_name_family],
            value_color=Color[d.slot_name_color].rgb(),
            header_font_size=round(skin.style.header_font_size * scale),
        )
        self.slot_name.set_value(self._slot_name)
        self.ui_layer.add(self.slot_name)

    def _init_widgets(self):
        # Bezel status LEDs at the screen edges (amber TC / blue ASM),
        # unless disabled in Setup.
        if features.CT_STATUS_LIGHTS and self.status_lights_enabled:
            d = active_skin().dashboard
            x, y, w, h = d.status_light_rect
            self.widget_layer.add(
                StatusLightsWidget(rect=(x, y, w, h)),
                StatusLightsWidget(rect=(active_skin().width - w - x, y, w, h)),
            )

    def set_slot_pages(self, count: int, active: int) -> None:
        """Reflect the available dashboard pages in the dot indicator."""
        self._slot_pages = (count, active)
        self.slot_dots.set_state(count, active)

    def set_slot_name(self, name: str) -> None:
        """Show the active slot's name in the footer label (empty hides it)."""
        self._slot_name = name
        self.slot_name.set_value(name)

    def update(self, bus, dt: float):
        self.ui_layer.update(dt)

        # plugin_layer is intentionally NOT updated here — gauge plugins
        # drive their widgets from PluginManager.update() in the main loop.
        self.widget_layer.update(bus, dt)

    def draw(self, surface, background):
        self.widget_layer.clear(surface, background)
        self.plugin_layer.clear(surface, background)
        self.ui_layer.clear(surface, background)
        return (
            self.widget_layer.draw(surface)
            + self.plugin_layer.draw(surface)
            + self.ui_layer.draw(surface)
        )

    def full_paint(self, surface, background):
        for layer in (self.widget_layer, self.plugin_layer, self.ui_layer):
            for sprite in layer.sprites():
                sprite.dirty = 1

        if background:
            surface.blit(background, (0, 0))

        for layer in (self.widget_layer, self.plugin_layer, self.ui_layer):
            layer.clear(surface, background)
            layer.draw(surface)

    def handle_event(self, event):
        self.setup_button.handle_event(event)
