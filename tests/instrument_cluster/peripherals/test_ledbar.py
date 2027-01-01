"""LP5036Bar on one chip (rev D) and on two (rev G, side lights), over a fake SMBus."""

import sys
import types

import pytest


class _Bus:
    """Records every register write per I2C address."""

    def __init__(self, missing=()):
        self.regs: dict[int, dict[int, int]] = {}
        self.missing = set(missing)

    def _chip(self, addr):
        if addr in self.missing:
            raise OSError(121, "Remote I/O error")  # NACK
        return self.regs.setdefault(addr, {})

    def write_byte_data(self, addr, reg, value):
        self._chip(addr)[reg] = value

    def read_byte_data(self, addr, reg):
        return self._chip(addr).get(reg, 0)

    def i2c_rdwr(self, msg):
        addr, data = msg
        regs = self._chip(addr)
        for k, byte in enumerate(data[1:]):
            regs[data[0] + k] = byte

    def close(self):
        pass


@pytest.fixture
def fake_smbus(monkeypatch):
    holder = {"missing": ()}
    buses = []

    def make(_bus):
        bus = _Bus(holder["missing"])
        buses.append(bus)
        return bus

    mod = types.ModuleType("smbus2")
    mod.SMBus = make
    mod.i2c_msg = types.SimpleNamespace(write=lambda addr, data: (addr, bytes(data)))
    monkeypatch.setitem(sys.modules, "smbus2", mod)
    return holder, buses


OUT0 = 0x14


def _colour(bus, addr, outs):
    return tuple(bus.regs[addr][OUT0 + o] for o in outs)


def test_single_chip_defaults_are_unchanged(fake_smbus):
    from instrument_cluster.peripherals.ledbar import LP5036Bar

    _, buses = fake_smbus
    bar = LP5036Bar(enable_pin=None, gamma=None)
    assert bar.NUM_PIXELS == 10 and bar.shift_pixels == 10
    bar.set_pixel(3, 10, 20, 30)
    bar.show()
    assert _colour(buses[0], 0x30, (9, 10, 11)) == (10, 20, 30)
    assert 0x31 not in buses[0].regs


def test_rev_g_drives_sixteen_pixels_on_two_chips(fake_smbus):
    from instrument_cluster.peripherals.ledbar import (
        REV_G_ADDRESSES,
        REV_G_CHANNEL_MAP,
        REV_G_SHIFT_PIXELS,
        LP5036Bar,
    )

    _, buses = fake_smbus
    bar = LP5036Bar(
        enable_pin=None,
        gamma=None,
        addresses=REV_G_ADDRESSES,
        channel_map=REV_G_CHANNEL_MAP,
        shift_pixels=REV_G_SHIFT_PIXELS,
    )
    assert bar.NUM_PIXELS == 16 and bar.shift_pixels == 10
    for i in range(16):
        bar.set_pixel(i, 100 + i, 150 + i, 200 + i)
    bar.show()
    bus = buses[0]
    for i, (chip, r, g, b) in enumerate(REV_G_CHANNEL_MAP):
        assert _colour(bus, REV_G_ADDRESSES[chip], (r, g, b)) == (
            100 + i,
            150 + i,
            200 + i,
        )
    # every pixel has its own outputs, and both chips got their brightness
    used = {(c, o) for c, *outs in REV_G_CHANNEL_MAP for o in outs}
    assert len(used) == 48
    for addr in REV_G_ADDRESSES:
        assert bus.regs[addr][0x00] & (1 << 6)  # CHIP_EN
        assert bus.regs[addr][0x08] == round(0.10 * 255)


def test_a_map_that_splits_a_module_is_refused(fake_smbus):
    from instrument_cluster.peripherals.ledbar import LP5036Bar

    with pytest.raises(ValueError):
        LP5036Bar(enable_pin=None, channel_map=[(0, 2, 3, 4)])


def test_missing_second_chip_raises_and_releases(fake_smbus):
    """create_ledbar tries rev G first: on a rev D bar the chip at 0x31 does
    not answer, and the attempt must fail cleanly so the single chip bar can
    take the bus and EN next."""
    from instrument_cluster.peripherals.ledbar import (
        REV_G_ADDRESSES,
        REV_G_CHANNEL_MAP,
        LP5036Bar,
    )

    holder, _ = fake_smbus
    holder["missing"] = (0x31,)
    with pytest.raises(OSError):
        LP5036Bar(
            enable_pin=None, addresses=REV_G_ADDRESSES, channel_map=REV_G_CHANNEL_MAP
        )
    bar = LP5036Bar(enable_pin=None)
    assert bar.NUM_PIXELS == 10


@pytest.mark.needs("CT_SHIFT_LIGHTS")
def test_shift_lights_stay_on_the_top_row():
    """With a 16 pixel bar the shift pattern must not reach the side lights."""
    from instrument_cluster.peripherals.ledbar import FakeLEDBar

    class _Bar(FakeLEDBar):
        NUM_PIXELS = 16

        @property
        def shift_pixels(self):
            return 10

    from instrument_cluster.core.vehicle.vehicle_bus import VehicleBus
    from instrument_cluster.peripherals.shift_lights import ShiftLights
    from instrument_cluster.telemetry.models import Bounds, Flags, TelemetryFrame

    lights = ShiftLights()
    lights.ledbar = _Bar()
    lights._render_cache = []
    frame = TelemetryFrame(
        car_id=24,
        engine_rpm=8700.0,
        current_gear=2,
        flags=Flags(car_on_track=True, in_gear=True),
        gear_ratios=[3.2, 2.4, 1.9],
        rpm_alert=Bounds(min=8300, max=8800),
    )
    bus = VehicleBus()
    bus.update_frame(frame)
    rows = []
    for _ in range(30):  # long enough to blink on and off
        lights.update(bus, 0.016)
        rows.append(lights._render_cache)
    off = (0, 0, 0)
    assert {len(row) for row in rows} == {16}
    assert any(c != off for row in rows for c in row[:10])
    assert all(c == off for row in rows for c in row[10:])
