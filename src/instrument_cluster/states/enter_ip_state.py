from __future__ import annotations

from typing import TYPE_CHECKING

from ..config import ConfigManager
from ..peripherals.display import is_raspberry_pi
from ..states.install_state import InstallState
from ..states.setup_state import SetupState
from ..states.state import State
from ..telemetry.mode import TelemetryMode
from ..ui.events import (
    BUTTON_BACK_RELEASED,
    ENTER_IP_DEL_BUTTON_RELEASED,
    ENTER_IP_KEYPAD_BUTTON_RELEASED,
    ENTER_IP_OK_BUTTON_RELEASED,
)
from ..ui.views.enter_ip_view import EnterIPContext, EnterIPView

if TYPE_CHECKING:
    from ..addons.feeds import FeedDescriptor
    from ..states.state_manager import StateManager


def connect_feed(
    state_manager: StateManager, descriptor: FeedDescriptor | None, ip: str
) -> None:
    """Use ``descriptor``'s feed with the device at ``ip``, typed or found."""
    if (
        descriptor is not None
        and descriptor.direct_reader is not None
        and not is_raspberry_pi()
    ):
        # Desktop: there is no proxy to install - the feed is read
        # in-process. Config the mode and hand back to the dashboard,
        # whose on_resume applies it (same hand-off as
        # InstallState._finalize_success on the appliance).
        ConfigManager.set_telemetry_mode(TelemetryMode.DIRECT, persist=False)
        ConfigManager.set_telemetry_feed(descriptor.id, persist=False)
        ConfigManager.set_direct_host(ip, persist=False)
        ConfigManager.last_connected(ip)
        state_manager.pop_state()
        return

    state_manager.change_state(
        InstallState(state_manager, descriptor=descriptor, ip=ip)
    )
    ConfigManager.last_connected(ip)


class EnterIPState(State):
    view_class = EnterIPView

    def __init__(
        self,
        state_manager: StateManager = None,
        descriptor: "FeedDescriptor" = None,
        recent_connected: list[str] | None = None,
    ):
        super().__init__(state_manager)

        self.descriptor = descriptor
        self._recent_connected = recent_connected or []

    def view_context(self):
        return EnterIPContext(
            recent_connected=self._recent_connected,
            title=self.descriptor.ip_prompt_title if self.descriptor else None,
        )

    def update(self, dt):
        super().update(dt)
        self.view.update(dt)

    def handle_event(self, event):
        # 1. View handles click animations / textfield focus
        self.view.handle_event(event)

        # 2. State handles Logic
        if event.type == BUTTON_BACK_RELEASED:
            return self.on_back_released()

        if event.type in (
            ENTER_IP_KEYPAD_BUTTON_RELEASED,
            ENTER_IP_DEL_BUTTON_RELEASED,
        ):
            return self.on_keypad_released(event)

        if event.type == ENTER_IP_OK_BUTTON_RELEASED:
            return self.on_ok_released()

        return False

    def on_back_released(self):
        self.state_manager.change_state(SetupState(self.state_manager))
        return True

    def on_ok_released(self):
        # Access data directly from the view
        ip = self.view.textfield.text.strip()

        if not self.is_valid_ipv4(ip):
            # Optional: Tell view to show error state?
            return True

        connect_feed(self.state_manager, self.descriptor, ip)
        return True

    def on_keypad_released(self, event):
        label = getattr(event, "label", None)
        if not label:
            return True

        # Manipulate View's TextField
        tf = self.view.textfield
        txt = tf.text

        if label == ".":
            if txt.count(".") < 3 and "." not in txt[-1:]:
                tf.set_text(txt + ".")
        elif label == "<":
            tf.set_text(txt[:-1])
            tf.cursor_position = min(tf.cursor_position, len(tf.text))
        elif label == "#":
            pass
        else:
            if len(label) >= 7:
                # Shortcut button (Recent IP) pressed
                tf.set_text(label)
                self.on_ok_released()
                return True
            else:
                tf.set_text(txt + label)
                tf.cursor_position = len(tf.text)

        tf.dirty = 1
        return True

    def is_valid_ipv4(self, ip_str):
        parts = ip_str.split(".")
        if len(parts) != 4:
            return False
        for part in parts:
            if part == "":
                return False
            if len(part) > 1 and part.startswith("0"):
                return False
            try:
                num = int(part)
            except ValueError:
                return False
            if num < 0 or num > 255:
                return False
        return True
