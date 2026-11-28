import os
import time
from abc import ABC, abstractmethod

from ..ui.colors import Color


class LEDBar(ABC):
    NUM_PIXELS: int

    @property
    def shift_pixels(self) -> int:
        """Pixels 0 .. shift_pixels - 1 are the shift-light row. A bar with
        more pixels (the side lights of the rev G board) keeps the rest for
        other uses; the shift lights leave them dark."""
        return self.NUM_PIXELS

    @abstractmethod
    def set_brightness(self, v: float) -> None:
        pass

    @abstractmethod
    def clear(self) -> None:
        pass

    @abstractmethod
    def set_pixel(self, i: int, r: int, g: int, b: int) -> None:
        pass

    @abstractmethod
    def fill(self, r: int, g: int, b: int) -> None:
        pass

    @abstractmethod
    def show(self) -> None:
        pass

    def reset(self) -> None:
        self.clear()
        self.show()

    def self_test(self, duration_s: float = 0.08) -> None:
        """
        Visual confirmation that the LEDBar is active.
        Default: flash blue briefly.
        """
        self.fill(*Color.BLUE.rgb())
        self.show()
        time.sleep(duration_s)
        self.clear()
        self.show()


class FakeLEDBar(LEDBar):
    NUM_PIXELS = 8

    def __init__(self) -> None:
        self._brightness = 1.0
        self._pixels = [Color.BLACK.rgb()] * self.NUM_PIXELS

    def set_brightness(self, v: float) -> None:
        self._brightness = float(v)

    def clear(self) -> None:
        self._pixels = [Color.BLACK.rgb()] * self.NUM_PIXELS

    def set_pixel(self, i: int, r: int, g: int, b: int) -> None:
        self._pixels[i] = (int(r), int(g), int(b))

    def fill(self, r, g, b):
        for i in range(self.NUM_PIXELS):
            self.set_pixel(i, r, g, b)

    def self_test(self, duration_s: float = 0.0) -> None:
        print(f"[{__class__.__name__}] self_test: OK")

    def show(self) -> None:
        def char(pixel: tuple[int, int, int]) -> str:
            return (
                "."
                if pixel == Color.BLACK.rgb()
                else (
                    "R"
                    if pixel == Color.RED.rgb()
                    else "O"
                    if pixel == Color.ORANGE.rgb()
                    else "G"
                    if pixel == Color.GREEN.rgb()
                    else "B"
                )
            )

        # visualization
        print(
            f"[{__class__.__name__}] {''.join(char(pixel) for pixel in self._pixels)}",
            end="\r",
            flush=True,
        )


class BlinktSPI(LEDBar):
    """
    Pimoroni Blinkt! over hardware SPI. Because we <3 fast.

    Wiring:
      DI->GPIO10 (MOSI)
      CI->GPIO11 (SCLK)
      5V/GND as usual
    """

    def __init__(
        self,
        num_pixels: int = 8,
        bus: int = 0,
        device: int = 0,
        max_speed_hz: int = 2_000_000,
    ):
        import spidev

        self.NUM_PIXELS = num_pixels
        self._spi = spidev.SpiDev()
        self._spi.open(bus, device)
        self._spi.max_speed_hz = max_speed_hz
        self._spi.mode = 0b00

        self._brightness = 0.10  # 0..1 (we map to 5-bit APA102 global)
        self._buf = [(0, 0, 0)] * self.NUM_PIXELS

        self.reset()

    def set_brightness(self, v: float) -> None:
        self._brightness = max(0.0, min(1.0, float(v)))

    def clear(self) -> None:
        self.fill(0, 0, 0)

    def set_pixel(self, i: int, r: int, g: int, b: int) -> None:
        if 0 <= i < self.NUM_PIXELS:
            self._buf[i] = (int(r), int(g), int(b))

    def fill(self, r: int, g: int, b: int) -> None:
        rgb = (int(r), int(g), int(b))
        self._buf = [rgb] * self.NUM_PIXELS

    def show(self) -> None:
        # APA102 frame:
        # start frame: 4x 0x00
        # LED frames: [0b111xxxxx, B, G, R] * N
        # end frame: at least (N+15)//16 bytes of 0xFF
        gb = int(self._brightness * 31)  # 0..31
        gb = 0 if gb < 0 else min(gb, 31)
        global_byte = 0b1110_0000 | gb

        # pre-allocate bytearray for speed
        # start(4) + LEDs(N*4) + end(N/16 rounded up)
        end_frame_len = max(4, (self.NUM_PIXELS + 15) // 16)
        out = bytearray([0x00] * 4)

        for r, g, b in self._buf:
            out.append(global_byte)
            out.append(b & 0xFF)  # B
            out.append(g & 0xFF)  # G
            out.append(r & 0xFF)  # R

        # append end frame
        out.extend([0x00] * end_frame_len)

        self._spi.xfer2(out)


"""
LP5036 shift-light bar driver.

Drop-in replacement for BlinktSPI. Same LEDBar interface, so nothing above
this class changes: set_pixel / fill / clear / set_brightness / show all keep
their existing semantics and signatures.

Requires: smbus2, gpiozero
    pip install smbus2 gpiozero

Register map is shared by LP5030 and LP5036 per TI's "hardware and software
compatible" claim, but the Linux and Zephyr in-tree drivers disagree on
whether LP5030 shifts OUT0_COLOR down to 0x12. If you spec the LP5030,
re-derive the base addresses from the datasheet before trusting this file.
"""


from collections.abc import Sequence

# Registers (LP5036, 12 modules / 36 channels)
_DEVICE_CONFIG0 = 0x00
_DEVICE_CONFIG1 = 0x01
_LED_CONFIG0 = 0x02
_LED_CONFIG1 = 0x03
_BANK_BRIGHTNESS = 0x04
_LED0_BRIGHTNESS = 0x08  # 0x08..0x13, one byte per RGB module
_OUT0_COLOR = 0x14  # 0x14..0x37, one byte per channel
_RESET = 0x38

# DEVICE_CONFIG0
_CHIP_EN = 1 << 6

# DEVICE_CONFIG1
_LED_GLOBAL_OFF = 1 << 0
_MAX_CURRENT_35MA = 1 << 1
_PWM_DITHERING_EN = 1 << 2
_AUTO_INCR_EN = 1 << 3
_POWER_SAVE_EN = 1 << 4
_LOG_SCALE_EN = 1 << 5

_NUM_MODULES = 12
_NUM_CHANNELS = _NUM_MODULES * 3

_ENABLE_DELAY_S = 0.0005
_DISABLE_DELAY_S = 0.00001


def _gamma_table(gamma: float = 2.2) -> bytes:
    return bytes(round(((i / 255.0) ** gamma) * 255.0) for i in range(256))


# Revokyte shift-light bar rev G (revokyte-carrier, tools/gen_ledbar.py): one
# U-shaped board, 16 RGB LEDs on two LP5036. U1 at 0x30 drives the left half,
# U3 at 0x31 the right half. Pixels 0-9 are the top bar left to right (the
# shift lights), 10-12 the left side top to bottom, 13-15 the right side top
# to bottom. Entries are (chip, red, green, blue) output indices, as the
# board's routing assigns them (printed by gen_ledbar.py on every build).
# Rev G replaces rev E / F (five side lights per side, 20 pixels), which were
# never built; the boards look the same on the bus, so only one map is kept.
REV_G_ADDRESSES: tuple[int, ...] = (0x30, 0x31)
REV_G_CHANNEL_MAP: tuple[tuple[int, int, int, int], ...] = (
    (0, 17, 16, 15),
    (0, 20, 19, 18),
    (0, 21, 22, 23),
    (0, 24, 25, 26),
    (0, 27, 28, 29),
    (1, 2, 1, 0),
    (1, 5, 4, 3),
    (1, 8, 7, 6),
    (1, 11, 10, 9),
    (1, 14, 13, 12),
    (0, 14, 13, 12),
    (0, 11, 10, 9),
    (0, 8, 7, 6),
    (1, 17, 16, 15),
    (1, 20, 19, 18),
    (1, 23, 22, 21),
)
REV_G_SHIFT_PIXELS = 10


class LP5036Bar(LEDBar):
    """
    Shift-light bar driven by one or more TI LP5036 over I2C (one bus, one
    shared EN line, a different address per chip).

    Wiring:
      SDA  -> GPIO2  (pin 3)
      SCL  -> GPIO3  (pin 5)
      EN   -> GPIO17 (pin 11), pulled down on the bar
      VCC  -> 3V3    (pin 1), or made on the bar (rev G)
      VLED -> from the main 5 V supply, NOT the Pi header

    The defaults are the ten-LED bar on one chip at 0x30 (rev D); the rev G
    board with its side lights is

        LP5036Bar(addresses=REV_G_ADDRESSES, channel_map=REV_G_CHANNEL_MAP,
                  shift_pixels=REV_G_SHIFT_PIXELS)

    CHANNEL_MAP / channel_map is the only board-specific part. Each entry is
    the (red, green, blue) output index for one physical LED, left to right,
    or (chip, red, green, blue) with chip an index into `addresses`. Keep each
    LED's three channels inside one module -- OUT 3n, 3n+1, 3n+2 -- because
    LEDn_BRIGHTNESS dims per module, not per channel. Permuting R/G/B
    *within* a triplet is free and lets layout route the shortest traces.
    """

    CHANNEL_MAP: Sequence[tuple[int, int, int]] = tuple(
        (3 * i, 3 * i + 1, 3 * i + 2) for i in range(10)
    )

    def __init__(
        self,
        num_pixels: int | None = None,
        bus: int = 1,
        address: int = 0x30,  # ADDR0=ADDR1=GND; 0x30..0x33 available
        enable_pin: int | None = 17,
        gamma: float | None = 2.2,
        max_current_35ma: bool = False,
        addresses: Sequence[int] | None = None,
        channel_map: Sequence[tuple[int, ...]] | None = None,
        shift_pixels: int | None = None,
    ):
        from smbus2 import SMBus

        self._addrs = tuple(addresses) if addresses is not None else (address,)
        cmap = channel_map if channel_map is not None else self.CHANNEL_MAP
        self._map = tuple(e if len(e) == 4 else (0, *e) for e in cmap)
        for chip, *outs in self._map:
            if not 0 <= chip < len(self._addrs):
                raise ValueError(
                    f"channel map names chip {chip}, have {len(self._addrs)}"
                )
            if len({o // 3 for o in outs}) != 1:
                raise ValueError(f"channels {outs} span more than one LP5036 module")
        if num_pixels is None:
            num_pixels = 10 if channel_map is None else len(self._map)
        if num_pixels > len(self._map):
            raise ValueError(
                f"channel map covers {len(self._map)} pixels, asked for {num_pixels}"
            )

        self.NUM_PIXELS = num_pixels
        self._shift_pixels = num_pixels if shift_pixels is None else shift_pixels
        self._addr = self._addrs[0]
        self._config1 = (
            _AUTO_INCR_EN
            | _PWM_DITHERING_EN
            | _LOG_SCALE_EN
            | (_MAX_CURRENT_35MA if max_current_35ma else 0)
        )
        # Power save deliberately left off: it costs wake latency on the first
        # frame after a dark period, and the dashboard is mains powered anyway.

        self._gamma = _gamma_table(gamma) if gamma else bytes(range(256))
        self._buf = [(0, 0, 0)] * self.NUM_PIXELS
        # one output buffer per chip, persistent: spare channels survive
        self._out = [bytearray(_NUM_CHANNELS) for _ in self._addrs]
        self._brightness = 0.10
        self._brightness_dirty = True

        self._en = None
        self._bus = None
        try:
            if enable_pin is not None:
                from gpiozero import DigitalOutputDevice

                self._en = DigitalOutputDevice(enable_pin, initial_value=False)
            self._bus = SMBus(bus)
            self._power_up()
        except Exception:
            # e.g. a chip that does not answer: release EN and the bus, so the
            # caller can try another configuration
            self._release()
            raise

    @property
    def shift_pixels(self) -> int:
        return self._shift_pixels

    # ---- lifecycle -------------------------------------------------------

    def _power_up(self) -> None:
        if self._en is not None:
            self._en.off()
            time.sleep(_DISABLE_DELAY_S)
            self._en.on()
            time.sleep(_ENABLE_DELAY_S)
        for chip in range(len(self._addrs)):
            self._write(_DEVICE_CONFIG0, _CHIP_EN, chip)
            self._write(_DEVICE_CONFIG1, self._config1, chip)
            self._write(_LED_CONFIG0, 0x00, chip)  # independent control, not bank
            self._write(_LED_CONFIG1, 0x00, chip)
        self._brightness_dirty = True
        self._out = [bytearray(_NUM_CHANNELS) for _ in self._addrs]
        self.show()

    def reset(self) -> None:
        for chip in range(len(self._addrs)):
            self._write(_RESET, 0xFF, chip)
        time.sleep(0.01)
        self._power_up()

    def close(self) -> None:
        for chip in range(len(self._addrs)):
            try:
                self._write(_DEVICE_CONFIG0, 0x00, chip)
            except OSError:
                pass
        self._release()

    def _release(self) -> None:
        if self._en is not None:
            self._en.off()
            self._en.close()
            self._en = None
        if self._bus is not None:
            self._bus.close()
            self._bus = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- LEDBar interface ------------------------------------------------

    def set_brightness(self, v: float) -> None:
        v = max(0.0, min(1.0, float(v)))
        if v != self._brightness:
            self._brightness = v
            self._brightness_dirty = True

    def clear(self) -> None:
        self.fill(0, 0, 0)

    def set_pixel(self, i: int, r: int, g: int, b: int) -> None:
        if 0 <= i < self.NUM_PIXELS:
            self._buf[i] = (int(r), int(g), int(b))

    def fill(self, r: int, g: int, b: int) -> None:
        self._buf = [(int(r), int(g), int(b))] * self.NUM_PIXELS

    def _flush(self) -> None:
        for chip in range(len(self._addrs)):
            if self._brightness_dirty:
                level = round(self._brightness * 255)
                self._write_block(_LED0_BRIGHTNESS, bytes([level]) * _NUM_MODULES, chip)
            self._write_block(_OUT0_COLOR, bytes(self._out[chip]), chip)
        self._brightness_dirty = False

    def show(self) -> None:
        g = self._gamma
        for i, (r, gr, b) in enumerate(self._buf):
            chip, r_out, g_out, b_out = self._map[i]
            out = self._out[chip]
            out[r_out] = g[r & 0xFF]
            out[g_out] = g[gr & 0xFF]
            out[b_out] = g[b & 0xFF]

        try:
            self._flush()
        except OSError:
            # I2C wedges under EMI. Toggle EN, re-init (which shows the
            # buffer again), retry once; if that fails let it propagate so
            # the caller can fall back.
            self._power_up()
            self._flush()

    def self_test(self) -> None:
        for chip, addr in enumerate(self._addrs):
            cfg = self._read(_DEVICE_CONFIG0, chip)
            if not cfg & _CHIP_EN:
                raise RuntimeError(
                    f"LP5036 at 0x{addr:02x} did not latch CHIP_EN "
                    f"(read 0x{cfg:02x}); check EN, VCC and I2C ACK"
                )
        for colour in ((255, 0, 0), (0, 255, 0), (0, 0, 255)):
            self.fill(*colour)
            self.show()
            time.sleep(0.12)
        self.clear()
        self.show()

    # ---- I2C plumbing ----------------------------------------------------

    def _write(self, reg: int, value: int, chip: int = 0) -> None:
        self._bus.write_byte_data(self._addrs[chip], reg, value)

    def _read(self, reg: int, chip: int = 0) -> int:
        return self._bus.read_byte_data(self._addrs[chip], reg)

    def _write_block(self, reg: int, payload: bytes, chip: int = 0) -> None:
        # write_i2c_block_data caps at 32 data bytes (SMBus limit), and a full
        # colour update is 36. Use a raw I2C transaction instead.
        from smbus2 import i2c_msg

        self._bus.i2c_rdwr(i2c_msg.write(self._addrs[chip], bytes([reg]) + payload))


def create_ledbar() -> LEDBar:
    # /dev/i2c-1 exists whenever I2C is enabled, whether or not the bar is
    # plugged in -- so probe the chip, don't just stat the device node.
    # The rev G bar (a second LP5036 at 0x31, side lights) first: a single
    # chip bar does not answer at 0x31, and the attempt cleans up after itself.
    if os.path.exists("/dev/i2c-1"):
        for kwargs in (
            dict(
                addresses=REV_G_ADDRESSES,
                channel_map=REV_G_CHANNEL_MAP,
                shift_pixels=REV_G_SHIFT_PIXELS,
            ),
            {},
        ):
            try:
                bar = LP5036Bar(**kwargs)
            except (OSError, RuntimeError, ImportError):
                continue
            try:
                bar.self_test()
                return bar
            except (OSError, RuntimeError):
                bar.close()
    if os.path.exists("/dev/spidev0.0"):
        bar = BlinktSPI()
        bar.self_test()
        return bar

    return FakeLEDBar()
