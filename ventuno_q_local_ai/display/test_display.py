"""Offline tests. No GPIO chip is opened and no physical pins are changed."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image
import display


class RecordingBus:
    def __init__(self):
        self.transfers = []
        self.resets = 0

    def reset(self):
        self.resets += 1

    def transfer(self, dc, chunks):
        self.transfers.append((dc, b"".join(chunks)))


class ProtocolTests(unittest.TestCase):
    def test_commands_and_parameters_are_zero_extended_big_endian(self):
        self.assertEqual(display.words((0x2A, 0x01, 0xDF)), b"\x00\x2a\x00\x01\x00\xdf")
        with self.assertRaises(ValueError):
            display.words((256,))

    def test_rgb565_pixel_order_without_extra_padding(self):
        image = Image.new("RGB", (4, 1))
        image.putdata([(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)])
        self.assertEqual(display.rgb565(image), bytes.fromhex("f800 07e0 001f ffff"))

    def test_mode_zero_msb_first_patterns(self):
        for value in range(256):
            states = display.byte_states(value, 1)
            self.assertEqual(len(states), 16)
            bits = []
            for low, high in zip(states[::2], states[1::2]):
                self.assertEqual(low[1], 0)
                self.assertEqual(high[1], 1)
                self.assertEqual(low[0], high[0])
                self.assertEqual(low[2:], (0, 1, 1))
                bits.append(high[0])
            self.assertEqual(int("".join(map(str, bits)), 2), value)

    def test_init_sequence_and_landscape(self):
        bus = RecordingBus()
        delays = []
        display.LCD(bus, sleep=delays.append).initialize()
        self.assertEqual(bus.resets, 1)
        self.assertEqual(bus.transfers[:2], [(0, b"\0\xb0"), (1, b"\0\0")])
        self.assertEqual(delays, [0.25, 0.10])
        self.assertIn((0, b"\0\x3a"), bus.transfers)
        self.assertIn((1, b"\0\x55"), bus.transfers)
        self.assertEqual(bus.transfers[-2:], [(0, b"\0\x36"), (1, b"\0\xe8")])

    def test_blank_startup_never_enables_scanout_until_explicit_reveal(self):
        bus = RecordingBus()
        delays = []
        lcd = display.LCD(bus, sleep=delays.append)
        lcd.initialize(blank=True)
        self.assertEqual(bus.resets, 1)
        self.assertIn((0, b'\0\x28'), bus.transfers)
        self.assertNotIn((0, b'\0\x29'), bus.transfers)
        self.assertEqual(delays, [.25])
        lcd.show(Image.new('RGB', (2, 2)))  # GRAM accepts writes while hidden.
        self.assertNotIn((0, b'\0\x29'), bus.transfers)
        lcd.set_visible(True)
        self.assertEqual(bus.transfers[-1], (0, b'\0\x29'))
        self.assertEqual(delays, [.25, .10])

    def test_rectangle_window_endpoints_and_pixels(self):
        bus = RecordingBus()
        progress = []
        display.LCD(bus).show(Image.new("RGB", (2, 2), "red"), 478, 318,
                              progress=lambda row, height: progress.append((row, height)))
        self.assertEqual(bus.transfers, [
            (0, b"\0\x2a"),
            (1, bytes.fromhex("0001 00de 0001 00df")),
            (0, b"\0\x2b"),
            (1, bytes.fromhex("0001 003e 0001 003f")),
            (0, b"\0\x2c"),
            (1, bytes.fromhex("f800 f800 f800 f800")),
        ])
        self.assertEqual(progress, [(2, 2)])

    def test_bounds_fail_before_transmission(self):
        bus = RecordingBus()
        lcd = display.LCD(bus)
        for x, y in [(-1, 0), (0, -1), (479, 0), (0, 319)]:
            with self.assertRaises(ValueError):
                lcd.show(Image.new("RGB", (2, 2)), x, y)
        self.assertEqual(bus.transfers, [])

    def test_render_and_cli_preview_do_not_access_gpio(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(display, "find_chip", side_effect=AssertionError("GPIO touched")):
            path = Path(temp) / "preview.png"
            self.assertEqual(display.main(["demo", "--preview", str(path)]), 0)
            with Image.open(path) as image:
                self.assertEqual(image.size, (480, 320))
                self.assertEqual(image.getpixel((30, 120)), (255, 0, 0))
            with self.assertRaises(FileExistsError):
                display.main(["demo", "--preview", str(path)])

    def test_requires_explicit_drive_or_preview(self):
        with patch.object(display, "find_chip", side_effect=AssertionError("GPIO touched")):
            with self.assertRaises(SystemExit) as result:
                display.main(["demo"])
            self.assertEqual(result.exception.code, 2)

    def test_never_requests_bluetooth_or_touch_lines(self):
        self.assertEqual(display.OFFSETS, (26, 27, 28, 106, 107))
        self.assertNotIn(85, display.OFFSETS)  # physical pin 11 / BT flow control
        self.assertNotIn(88, display.OFFSETS)  # physical pin 26 / touch CS


class FakeLines:
    def __init__(self):
        self.values = []
        self.released = False
        self.request_args = None

    def request(self, **kwargs):
        self.request_args = kwargs

    def set_values(self, values):
        self.values.append(tuple(values))

    def release(self):
        self.released = True


class FakeChip:
    def __init__(self):
        self.lines = FakeLines()
        self.closed = False

    def get_lines(self, offsets):
        self.offsets = offsets
        return self.lines

    def close(self):
        self.closed = True


class FakeGpiod:
    LINE_REQ_DIR_OUT = 3


class BusTests(unittest.TestCase):
    def setUp(self):
        safety = patch.object(display, "verify_direct_header")
        safety.start()
        self.addCleanup(safety.stop)
        native = patch.object(display, 'NATIVE_LIBRARY')
        native.start().is_file.return_value = False
        self.addCleanup(native.stop)

    def test_cs_stays_asserted_across_chunks_and_cleanup_releases(self):
        chip = FakeChip()
        with patch.object(display, "find_chip", return_value=(FakeGpiod, chip, "/fake")):
            bus = display.GPIOBus()
            bus.transfer(1, (b"\x80", b"\x01"))
            self.assertEqual(chip.lines.request_args["default_vals"], display.IDLE)
            self.assertEqual(chip.lines.values[0][2], 1)
            self.assertTrue(all(value[2] == 0 for value in chip.lines.values[1:-1]))
            self.assertEqual(chip.lines.values[-1], display.IDLE)
            bus.close()
        self.assertTrue(chip.lines.released)
        self.assertTrue(chip.closed)

    def test_blank_context_still_verifies_safety_and_releases_gpio(self):
        chip = FakeChip()
        with patch.object(display, 'find_chip', return_value=(FakeGpiod, chip, '/fake')), \
             patch.object(display, 'verify_direct_header') as safety, \
             patch.object(display.time, 'sleep'), \
             patch.object(display.LCD, 'initialize') as initialize:
            with display.connected_display(blank=True) as lcd:
                self.assertIsInstance(lcd, display.LCD)
                safety.assert_called_once_with(chip)
                initialize.assert_called_once_with(blank=True)
        self.assertTrue(chip.lines.released)
        self.assertTrue(chip.closed)

    def test_blank_mode_does_not_bypass_safety_refusal(self):
        chip = FakeChip()
        with patch.object(display, 'find_chip', return_value=(FakeGpiod, chip, '/fake')), \
             patch.object(display, 'verify_direct_header', side_effect=RuntimeError('unsafe boot')):
            with self.assertRaisesRegex(RuntimeError, 'unsafe boot'):
                with display.connected_display(blank=True):
                    self.fail('Unsafe context opened')
        self.assertIsNone(chip.lines.request_args)
        self.assertTrue(chip.closed)

    def test_generator_error_deasserts_cs(self):
        chip = FakeChip()
        def broken():
            yield b"\xff"
            raise RuntimeError("transfer input failed")
        with patch.object(display, "find_chip", return_value=(FakeGpiod, chip, "/fake")):
            bus = display.GPIOBus()
            with self.assertRaisesRegex(RuntimeError, "transfer input failed"):
                bus.transfer(0, broken())
            self.assertEqual(chip.lines.values[-1], (0, 0, 1, 0, 1))
            bus.close()
        self.assertTrue(chip.lines.released)


class SafetyLine:
    DIRECTION_INPUT, DIRECTION_OUTPUT = 1, 2

    def __init__(self, consumer, direction):
        self.owner, self.mode = consumer, direction

    def consumer(self):
        return self.owner

    def direction(self):
        return self.mode


class DirectHeaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tree = Path(self.temp.name) / "tree"
        self.uart = Path(self.temp.name) / "uart"
        self.node = self.tree / "soc@0/geniqup@ac0000/serial@a88000"
        (self.node / "bluetooth").mkdir(parents=True)
        (self.node / "status").write_bytes(b"disabled\0")
        (self.node / "bluetooth/status").write_bytes(b"disabled\0")
        self.lines = {offset: SafetyLine(name, 1 if mode == "input" else 2)
                      for offset, name, mode in display.TOUCH_HOGS}
        self.chip = type("Chip", (), {"get_line": lambda _, offset: self.lines[offset]})()

    def verify(self):
        display.verify_direct_header(self.chip, self.tree, self.uart)

    def test_accepts_disabled_uart_and_kernel_hogs(self):
        self.verify()

    def test_rejects_enabled_uart(self):
        (self.node / "status").write_bytes(b"okay\0")
        with self.assertRaisesRegex(RuntimeError, "boot configuration"):
            self.verify()

    def test_rejects_enabled_bt_child(self):
        (self.node / "bluetooth/status").write_bytes(b"okay\0")
        with self.assertRaisesRegex(RuntimeError, "boot configuration"):
            self.verify()

    def test_rejects_bound_uart(self):
        (self.uart / "driver").mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, "still bound"):
            self.verify()

    def test_rejects_irq_configured_as_output(self):
        self.lines[85].mode = 2
        with self.assertRaisesRegex(RuntimeError, "GPIO 85"):
            self.verify()

    def test_rejects_unowned_touch_chip_select(self):
        self.lines[88].owner = ""
        with self.assertRaisesRegex(RuntimeError, "GPIO 88"):
            self.verify()

    def test_rejects_touch_cs_configured_as_input(self):
        self.lines[88].mode = 1
        with self.assertRaisesRegex(RuntimeError, "GPIO 88"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
