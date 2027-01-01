"""Which shift light comes on when, and in which color.

By default the rpm is computed for each car and gear (``core/vehicle/ecu.py``).
An exclusive dashboard provider may bring a pattern of its own, also with fixed
rpm (see ``GenericPlugin.provider_loaded``).
"""

from __future__ import annotations

from dataclasses import dataclass

from ..ui.colors import RGB, Color

LEFT_TO_RIGHT = "left_to_right"
OUTSIDE_IN = "outside_in"


def _rgb(color: str) -> RGB:
    """'#RRGGBB' as a tuple."""
    return tuple(bytes.fromhex(color[1:]))


@dataclass(frozen=True)
class ShiftLightPattern:
    order: str
    # One per step, in the order they come on. From left to right a step lights
    # a single LED, from the outside in a pair of them.
    colors: tuple[RGB, ...]
    # All LEDs blink in it at the shift point.
    shift_color: RGB
    # The rpm of each step, then the one at which all blink. None: computed.
    rpm: tuple[float, ...] | None = None
    # The same for the gears that differ from it.
    rpm_by_gear: dict[int, tuple[float, ...]] | None = None

    @classmethod
    def from_spec(cls, spec: dict) -> ShiftLightPattern:
        """From ``{pattern, colors, shift_color, rpm?, rpm_by_gear?}``."""
        rpm = spec.get("rpm")
        return cls(
            order=spec["pattern"],
            colors=tuple(_rgb(color) for color in spec["colors"]),
            shift_color=_rgb(spec["shift_color"]),
            rpm=tuple(map(float, rpm)) if rpm else None,
            rpm_by_gear={
                int(gear): tuple(map(float, own))
                for gear, own in spec.get("rpm_by_gear", {}).items()
            }
            or None,
        )

    def _step_of(self, pixel: int, count: int) -> int:
        """The step that lights a pixel in a row of ``count``."""
        if self.order == OUTSIDE_IN:
            pixel = min(pixel, count - 1 - pixel)
            count = (count + 1) // 2
        # A row longer than the pattern spreads the steps over it.
        return pixel * len(self.colors) // count

    def pixels(self, steps_lit: int, count: int) -> list[RGB]:
        """The row of ``count`` LEDs with that many steps on."""
        off = Color.BLACK.rgb()
        steps = (self._step_of(pixel, count) for pixel in range(count))
        return [self.colors[s] if s < steps_lit else off for s in steps]


STANDARD = ShiftLightPattern(
    order=LEFT_TO_RIGHT,
    colors=(Color.GREEN.rgb(),) * 4
    + (Color.ORANGE.rgb(),) * 2
    + (Color.RED.rgb(),) * 2,
    shift_color=Color.RED.rgb(),
)
