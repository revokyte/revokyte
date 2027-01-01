"""The order, colors and rpm of the shift lights, as a design sets them."""

import pytest

from instrument_cluster.core.vehicle.vehicle_bus import VehicleBus
from instrument_cluster.peripherals.shift_light_pattern import (
    STANDARD,
    ShiftLightPattern,
)
from instrument_cluster.peripherals.shift_lights import ShiftLights
from instrument_cluster.plugins.shift_lights import ShiftLightsPlugin
from instrument_cluster.telemetry.models import Bounds, Flags, TelemetryFrame

pytestmark = pytest.mark.needs("CT_SHIFT_LIGHTS")

OFF = (0, 0, 0)
RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


def _spec(pattern: str, rpm: list[int] | None = None) -> dict:
    steps = {"left_to_right": 8, "outside_in": 4}[pattern]
    spec = {
        "pattern": pattern,
        "colors": ["#00FF00"] * (steps - 1) + ["#FF0000"],
        "shift_color": "#0000FF",
    }
    return spec if rpm is None else {**spec, "rpm": rpm}


def _lit(pattern: ShiftLightPattern, steps: int, count: int = 8) -> str:
    return "".join("." if c == OFF else "x" for c in pattern.pixels(steps, count))


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ("outside_in", ["x......x", "xx....xx", "xxx..xxx"]),
        ("left_to_right", ["x.......", "xx......", "xxx....."]),
    ],
)
def test_the_order_of_the_steps(order, expected):
    pattern = ShiftLightPattern.from_spec(_spec(order))
    assert [_lit(pattern, n) for n in (1, 2, 3)] == expected
    assert _lit(pattern, 0) == "........"
    assert _lit(pattern, len(pattern.colors)) == "xxxxxxxx"


def test_a_longer_row_is_filled():
    pattern = ShiftLightPattern.from_spec(_spec("left_to_right"))
    lit = [_lit(pattern, steps, count=10).count("x") for steps in range(9)]
    assert lit == sorted(set(lit))
    assert lit[-1] == 10


def test_a_longer_row_stays_mirrored():
    pattern = ShiftLightPattern.from_spec(_spec("outside_in"))
    assert _lit(pattern, 4, count=10) == "x" * 10
    for steps in range(5):
        row = pattern.pixels(steps, 10)
        assert row == row[::-1]


def test_the_standard_runs_from_green_on_the_left_to_red_on_the_right():
    green, orange, red = (0, 200, 0), (255, 140, 0), (200, 0, 0)
    assert STANDARD.pixels(8, 8) == [green] * 4 + [orange] * 2 + [red] * 2
    assert STANDARD.pixels(3, 8) == [green] * 3 + [OFF] * 5


def _run(lights: ShiftLights, rpm: float, gear: int = 3) -> list:
    """The row after the rpm has settled."""
    bus = VehicleBus()
    bus.update_frame(
        TelemetryFrame(
            car_id=999999,
            engine_rpm=rpm,
            current_gear=gear,
            flags=Flags(car_on_track=True, in_gear=True),
            rpm_alert=Bounds(min=8300, max=8800),
        )
    )
    for _ in range(4):
        lights.update(bus, 0.001)
    return lights._render_cache


@pytest.mark.parametrize("order", ["left_to_right", "outside_in"])
def test_the_computed_steps_lead_up_to_the_shift_point(order):
    lights = ShiftLights()
    lights.pattern = ShiftLightPattern.from_spec(_spec(order))
    _run(lights, 1000.0)
    shift = lights.controller.target_rpm
    thresholds = lights.controller._thresholds_by_gear[3]
    blink = lights.controller._alert_rpm_by_gear[3]

    assert len(thresholds) == len(lights.pattern.colors)
    assert thresholds == sorted(thresholds)
    assert thresholds[0] == pytest.approx(shift * 0.80)
    assert thresholds[-1] < blink < shift
    assert _run(lights, shift * 0.79) == [OFF] * 8
    assert _run(lights, shift * 0.805)[0] == GREEN
    assert OFF not in _run(lights, (thresholds[-1] + blink) / 2)
    assert _run(lights, 8790.0) == [BLUE] * 8


@pytest.mark.parametrize("gear", [1, 3, 6])
def test_own_rpm_hold_in_every_gear_whatever_the_car(gear):
    """The car's limiter is 8800, so the computed bar would still be dark."""
    lights = ShiftLights()
    lights.pattern = ShiftLightPattern.from_spec(
        _spec("left_to_right", [4000, 4200, 4400, 4600, 4800, 5000, 5200, 5400, 5600])
    )
    for rpm, lit in ((3999, 0), (4000, 1), (4199, 1), (4200, 2), (5399, 7), (5599, 8)):
        assert sum(led != OFF for led in _run(lights, rpm, gear)) == lit, rpm
    assert _run(lights, 5600, gear) == [BLUE] * 8
    assert lights.controller.target_rpm == 5600


def test_a_gear_can_have_rpm_of_its_own():
    spec = _spec("outside_in", [5000, 5200, 5400, 5600, 5800])
    spec["rpm_by_gear"] = {"1": [4000, 4200, 4400, 4600, 4800]}
    lights = ShiftLights()
    lights.pattern = ShiftLightPattern.from_spec(spec)
    for gear, lit, blinks_at in ((1, 4, 4800), (2, 0, 5800), (1, 4, 4800)):
        assert sum(led != OFF for led in _run(lights, 4700, gear)) == 2 * lit, gear
        assert _run(lights, blinks_at, gear) == [BLUE] * 8
        assert lights.controller.target_rpm == blinks_at


@pytest.mark.parametrize(
    ("blink", "changes"),
    [({}, 20), ({"blink": "slow"}, 15), ({"blink": "fast"}, 30), ({"blink": "off"}, 0)],
)
def test_blinking_at_the_shift_point(blink, changes):
    """In three seconds, in steps of 4 ms."""
    lights = ShiftLights()
    lights.pattern = ShiftLightPattern.from_spec({**_spec("outside_in"), **blink})
    rows = [_run(lights, 8790.0) for _ in range(752)][2:]
    assert all(row in ([BLUE] * 8, [OFF] * 8) for row in rows)
    assert sum(a != b for a, b in zip(rows, rows[1:])) == pytest.approx(changes, abs=1)


class _Provider:
    def __init__(self, spec):
        self._spec = spec

    def shift_lights(self):
        return self._spec


def test_the_plugin_takes_the_pattern_of_the_provider():
    plugin = ShiftLightsPlugin(VehicleBus())
    plugin.setup()
    assert plugin._peripheral.pattern is STANDARD

    for without in (_Provider(None), object()):
        plugin.provider_loaded(without)
        assert plugin._peripheral.pattern is STANDARD

    plugin.provider_loaded(_Provider(_spec("outside_in")))
    assert plugin._peripheral.pattern.order == "outside_in"

    # Status lights switched on or off: the peripheral is built anew.
    plugin.relayout(plugin.layout)
    assert plugin._peripheral.pattern.order == "outside_in"
