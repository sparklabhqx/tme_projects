#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Display-only bring-up for an MPI3501-style ILI9486 Pi LCD on VENTUNO Q.

No hardware is touched without --drive. See WIRING.md for direct header mounting.
GPIO/SPI fallback with an optional native edge loop; not a desktop or an
8-bit ILI9486 interface. The native writer still uses checked kernel GPIO handles.
"""
import argparse
from contextlib import contextmanager
from pathlib import Path
import sys
import time

from PIL import Image, ImageDraw, ImageFont
from native_gpio import LIBRARY as NATIVE_LIBRARY, NativeLines

WIDTH, HEIGHT = 480, 320
CHIP_LABEL = "f100000.pinctrl"
# Physical JHAT pins 19, 23, 24, 18, 22 respectively. NOT Raspberry Pi BCM IDs.
OFFSETS = (26, 27, 28, 106, 107)
SIGNALS = ("MOSI", "SCLK", "LCD_CS", "DC", "RESET")
IDLE = (0, 0, 1, 1, 1)
# Kernel GPIO hogs keep the unused touch circuitry safe from boot onwards.
TOUCH_HOGS = ((85, "ventuno-touch-irq-safe", "input"),
              (25, "ventuno-touch-miso-safe", "input"),
              (88, "ventuno-touch-cs-safe", "output"))


def words(values):
    """Pi-board shift registers require each command/parameter as 00 xx."""
    return b"".join(bytes((0, value)) for value in values)


def rgb565(image):
    """Pixel data is packed RGB565 big-endian, NOT zero-padded RGB bytes."""
    data = image.convert("RGB").tobytes()
    out = bytearray(len(data) // 3 * 2)
    for i in range(0, len(data), 3):
        r, g, b = data[i:i + 3]
        value = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
        j = i // 3 * 2
        out[j:j + 2] = bytes((value >> 8, value & 255))
    return bytes(out)


def byte_states(value, dc):
    """SPI mode 0, MSB first: set data with clock low, then raise clock."""
    return tuple(
        (int(bool(value & (1 << bit))), clock, 0, dc, 1)
        for bit in range(7, -1, -1) for clock in (0, 1)
    )


def find_chip():
    import gpiod  # Ubuntu python3-libgpiod 1.6.x; only needed on the board.
    compatible = Path("/sys/firmware/devicetree/base/compatible").read_bytes()
    if b"arduino,monza" not in compatible.split(b"\0"):
        raise RuntimeError("Not the verified VENTUNO Q/Monza device tree; refusing GPIO access")
    for path in sorted(Path("/dev").glob("gpiochip*")):
        chip = gpiod.Chip(str(path))
        if chip.label() == CHIP_LABEL:
            return gpiod, chip, str(path)
        chip.close()
    raise RuntimeError(f"GPIO controller {CHIP_LABEL!r} not found")


def verify_direct_header(chip, tree=Path("/sys/firmware/devicetree/base"),
                         uart=Path("/sys/bus/platform/devices/a88000.serial")):
    """Fail closed unless boot disabled BT's UART and installed the touch hogs."""
    node = tree / "soc@0/geniqup@ac0000/serial@a88000"
    for status in (node / "status", node / "bluetooth/status"):
        if not status.exists() or status.read_bytes().rstrip(b"\0") != b"disabled":
            raise RuntimeError("Direct-header boot configuration is not active; do not mount the LCD")
    if (uart / "driver").exists():
        raise RuntimeError("Bluetooth UART is still bound; do not mount the LCD")
    for offset, consumer, direction in TOUCH_HOGS:
        line = chip.get_line(offset)
        expected = line.DIRECTION_INPUT if direction == "input" else line.DIRECTION_OUTPUT
        if line.consumer() != consumer or line.direction() != expected:
            raise RuntimeError(f"Touch safety GPIO {offset} is not held by the expected kernel hog")


def check():
    """Read line metadata only; do not request or change any GPIO."""
    _, chip, path = find_chip()
    busy = []
    try:
        print(f"GPIO controller: {path} [{chip.label()}]")
        verify_direct_header(chip)
        print("Boot safety: Bluetooth UART disabled; touch IRQ/MISO inputs, touch CS held high")
        for offset, signal in zip(OFFSETS, SIGNALS):
            line = chip.get_line(offset)
            used = line.is_used()
            print(f"  {signal:6s} offset {offset:3d}: "
                  f"{'BUSY' if used else 'available'} {line.consumer() or ''}")
            if used:
                busy.append(signal)
    finally:
        chip.close()
    if busy:
        raise RuntimeError("Do not override occupied lines: " + ", ".join(busy))
    print("Software prerequisites OK. This does NOT verify wiring or a connected LCD.")


class GPIOBus:
    """Own five LCD outputs; unused touch pins remain owned by kernel GPIO hogs."""
    def __init__(self, backend='auto'):
        if backend not in ('auto', 'native', 'python'):
            raise ValueError('GPIO backend must be auto, native, or python')
        self.native = backend == 'native' or (backend == 'auto' and NATIVE_LIBRARY.is_file())
        self.backend = 'native-v2' if self.native else 'python-v1'
        gpiod, self.chip, self.path = find_chip()
        self.requested = False
        self.lines = None
        try:
            verify_direct_header(self.chip)
            self.lines = NativeLines(self.path) if self.native else self.chip.get_lines(OFFSETS)
            self.patterns = {} if self.native else {
                dc: tuple(byte_states(value, dc) for value in range(256))
                for dc in (0, 1)
            }
            self.lines.request(consumer="ventuno-lcd", type=gpiod.LINE_REQ_DIR_OUT,
                               default_vals=IDLE)
            self.requested = True
        except BaseException:
            # Also release if a signal arrived just after successful acquisition,
            # before requested=True. Never mask the original failure/cancellation.
            try:
                if self.lines is not None:
                    self.lines.release()
            except Exception:
                pass
            finally:
                self.chip.close()
            raise

    def reset(self):
        self.lines.set_values(IDLE)
        time.sleep(0.02)
        self.lines.set_values((0, 0, 1, 1, 0))
        time.sleep(0.02)
        self.lines.set_values(IDLE)
        time.sleep(0.15)

    def transfer(self, dc, chunks):
        if self.native:
            return self.lines.transfer(dc, chunks)
        # Keep CS asserted across all chunks, including an entire pixel frame.
        patterns = self.patterns[dc]
        set_values = self.lines.set_values
        set_values((0, 0, 1, dc, 1))
        set_values((0, 0, 0, dc, 1))
        try:
            for chunk in chunks:
                for value in chunk:
                    for state in patterns[value]:
                        set_values(state)
        finally:
            # Finish the clock cycle before deselecting the LCD.
            set_values((0, 0, 0, dc, 1))
            set_values((0, 0, 1, dc, 1))

    def close(self):
        if self.requested:
            try:
                self.lines.set_values(IDLE)
            finally:
                try:
                    self.lines.release()
                finally:
                    self.requested = False
                    self.chip.close()


class LCD:
    def __init__(self, bus, sleep=time.sleep):
        self.bus = bus
        self.sleep = sleep

    def command(self, command, parameters=()):
        self.bus.transfer(0, (words((command,)),))
        if parameters:
            self.bus.transfer(1, (words(parameters),))

    def set_visible(self, visible):
        """Gate scanout, not GPIO safety or GRAM writes; no backlight control."""
        self.command(0x29 if visible else 0x28)
        if visible:
            self.sleep(0.10)

    def initialize(self, *, blank=False):
        # Upstream Linux waveshare/rpi-lcd-35 ILI9486 initialization.
        # Use the explicit B0=00 parameter from staging/fbtft/fb_ili9486.c.
        # Remaining sequence: linux v6.8 gpu/drm/tiny/ili9486.c (see README).
        self.bus.reset()
        self.command(0xB0, (0x00,))
        self.command(0x11)  # sleep out
        self.sleep(0.25)
        self.command(0x3A, (0x55,))  # 16-bit pixels
        self.command(0xC2, (0x44,))
        self.command(0xC5, (0, 0, 0, 0))
        self.command(0xE0, (0x0F, 0x1F, 0x1C, 0x0C, 0x0F, 0x08, 0x48, 0x98,
                            0x37, 0x0A, 0x13, 0x04, 0x11, 0x0D, 0))
        gamma = (0x0F, 0x32, 0x2E, 0x0B, 0x0D, 0x05, 0x47, 0x75,
                 0x37, 0x06, 0x10, 0x03, 0x24, 0x20, 0)
        self.command(0xE1, gamma)
        self.command(0xE2, gamma)
        self.set_visible(not blank)  # UI may reveal only after its first frame.
        self.command(0x36, (0xE8,))  # upstream landscape: MX | MY | MV | BGR

    def show(self, image, x=0, y=0, progress=None):
        w, h = image.size
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > WIDTH or y + h > HEIGHT:
            raise ValueError("Image region is outside the 480x320 display")
        x_end, y_end = x + w - 1, y + h - 1
        self.command(0x2A, (x >> 8, x & 255, x_end >> 8, x_end & 255))
        self.command(0x2B, (y >> 8, y & 255, y_end >> 8, y_end & 255))
        self.command(0x2C)
        data = rgb565(image)

        def rows():
            stride = w * 2
            for row in range(h):
                yield data[row * stride:(row + 1) * stride]
                if progress and ((row + 1) % 32 == 0 or row + 1 == h):
                    progress(row + 1, h)

        self.bus.transfer(1, rows())


@contextmanager
def connected_display(*, blank=False, backend='auto'):
    bus = GPIOBus(backend=backend)
    try:
        lcd = LCD(bus)
        lcd.initialize(blank=blank)
        yield lcd
    finally:
        bus.close()


def font(size):
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default()


def render(message=None):
    image = Image.new("RGB", (WIDTH, HEIGHT), "#111827")
    draw = ImageDraw.Draw(image)
    draw.text((20, 16), "VENTUNO Q", fill="white", font=font(34))
    draw.text((20, 62), "SPI hardware display test", fill="#94a3b8", font=font(20))
    colours = ("red", "lime", "blue", "white", "black", "yellow")
    for index, colour in enumerate(colours):
        draw.rectangle((20 + index * 73, 110, 89 + index * 73, 165), fill=colour)
    if message is None:
        draw.text((20, 190), "Text / icons / sensor values", fill="white", font=font(25))
        draw.text((20, 231), "DIRECT HEADER - TOUCH IDLE", fill="#94a3b8", font=font(17))
    else:
        # A bounded single-line status; applications can draw their own PIL image.
        while draw.textbbox((0, 0), message, font=font(25))[2] > WIDTH - 40 and message:
            message = message[:-1]
        draw.text((20, 196), message, fill="white", font=font(25))
    draw.rectangle((0, 0, WIDTH - 1, HEIGHT - 1), outline="#22d3ee", width=2)
    draw.text((20, 281), "480 x 320  |  GPIO SPI bring-up", fill="#94a3b8", font=font(18))
    return image


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("check", help="Read GPIO availability only; no pin changes")
    for name in ("demo", "text", "image"):
        command = sub.add_parser(name)
        if name == "text":
            command.add_argument("message")
        if name == "image":
            command.add_argument("file", type=Path)
        command.add_argument("--preview", type=Path, help="Save PNG without touching GPIO")
        command.add_argument("--drive", action="store_true", help="Drive the MOUNTED LCD; read WIRING.md first")
    args = parser.parse_args(argv)
    if args.action == "check":
        check()
        return 0
    if not args.drive and args.preview is None:
        parser.error("Choose --preview FILE (safe offline) or --drive (connected hardware)")
    if args.action == "image":
        with Image.open(args.file) as source:
            if source.size != (WIDTH, HEIGHT):
                parser.error("Input image must be exactly 480x320")
            image = source.convert("RGB")
    else:
        image = render(args.message if args.action == "text" else None)
    if args.preview:
        # Refuse to overwrite an existing user file.
        with args.preview.open("xb") as output:
            image.save(output, format="PNG")
        print(f"Preview saved: {args.preview}")
    if args.drive:
        print("GPIO bit-banged SPI: native writer if built, otherwise slow Python fallback.", flush=True)
        print("Ctrl-C stops transfers. No refresh loop or background service is started.", flush=True)
        start = time.monotonic()
        with connected_display() as lcd:
            lcd.show(image, progress=lambda row, height: print(
                f"  {row}/{height} rows ({time.monotonic() - start:.1f}s)", flush=True))
        print("Transfer finished; visually check colours, text and orientation.")
        print("Successful transmission alone does not prove that the LCD displayed it.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped; GPIO lines released.", file=sys.stderr)
        sys.exit(130)
    except (OSError, RuntimeError, ValueError, ImportError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
