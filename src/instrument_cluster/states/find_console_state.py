from __future__ import annotations

from typing import TYPE_CHECKING

from ..addons.console_search import ConsoleSearch
from ..config import ConfigManager
from ..states.enter_ip_state import EnterIPState, connect_feed
from ..states.setup_state import SetupState
from ..states.state import State
from ..ui.events import BUTTON_BACK_RELEASED, FIND_CONSOLE_MANUAL_RELEASED
from ..ui.views.find_console_view import FindConsoleContext, FindConsoleView

if TYPE_CHECKING:
    from ..addons.feeds import FeedDescriptor
    from ..addons.console_search import FoundConsole
    from ..states.state_manager import StateManager

# How long the outcome stays readable before the next screen takes over.
_RESULT_S = 1.5


class FindConsoleState(State):
    """Setup for a feed whose device can be searched for (``finder``).

    Takes the place of typing an address: a device that answers is connected
    as if its address had been entered. When nothing answers, or on "Enter
    IP", the address screen takes over.
    """

    view_class = FindConsoleView

    def __init__(
        self,
        state_manager: StateManager = None,
        descriptor: "FeedDescriptor" = None,
    ):
        super().__init__(state_manager)
        self.descriptor = descriptor
        self._search: ConsoleSearch | None = None
        self._elapsed = 0.0
        self._found: FoundConsole | None = None
        self._result_for: float | None = None  # seconds the outcome has shown

    def view_context(self):
        return FindConsoleContext(
            title=self.descriptor.label, device=self.descriptor.finder.device
        )

    def enter(self, screen):
        rects = super().enter(screen)
        self._search = ConsoleSearch(
            self.descriptor.finder,
            # Duck-typed like plugin_manager: set by main, absent in tests.
            getattr(self.state_manager, "signal_pipeline", None),
        )
        return rects

    def exit(self):
        # Whatever comes next may need the port, or the feed running again.
        if self._search is not None:
            self._search.cancel()
        super().exit()

    def update(self, dt):
        super().update(dt)
        self.view.update(dt)

        if self._result_for is not None:
            self._result_for += dt
            if self._result_for >= _RESULT_S:
                self._leave()
            return

        self._elapsed += dt
        self.view.show_searching(int(self._elapsed * 2) % 4)
        if self._search.done:
            self._found = self._search.found
            self._result_for = 0.0
            device = self.descriptor.finder.device
            self.view.show_result(
                f"{device} found: {self._found.ip}"
                if self._found
                else f"No {device} found"
            )

    def _leave(self):
        if self._found is not None:
            connect_feed(self.state_manager, self.descriptor, self._found.ip)
        else:
            self._enter_ip()

    def _enter_ip(self):
        self.state_manager.change_state(
            EnterIPState(
                state_manager=self.state_manager,
                descriptor=self.descriptor,
                recent_connected=ConfigManager.get_config().recent_connected or [],
            )
        )

    def handle_event(self, event) -> bool:
        self.view.handle_event(event)

        if event.type == BUTTON_BACK_RELEASED:
            self.state_manager.change_state(SetupState(self.state_manager))
            return True

        if event.type == FIND_CONSOLE_MANUAL_RELEASED:
            self._enter_ip()
            return True

        return False
