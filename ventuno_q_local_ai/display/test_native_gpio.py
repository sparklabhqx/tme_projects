"""Offline native-wrapper tests; C waveform/syscall tests run in build-native.sh."""
import ctypes
import errno
import unittest
from unittest.mock import MagicMock, patch

import display
import native_gpio as native
from test_display import FakeChip, FakeGpiod


class NativeWrapperTests(unittest.TestCase):
    def setUp(self):
        self.library = MagicMock()
        self.library.lcd_gpio_open.return_value = 17
        self.library.lcd_gpio_set.return_value = 0
        self.library.lcd_gpio_write.return_value = 0
        loader = patch.object(native, 'load_library', return_value=self.library)
        loader.start()
        self.addCleanup(loader.stop)
        self.lines = native.NativeLines('/fake')

    def request(self):
        self.lines.request(consumer='ventuno-lcd', type=3, default_vals=display.IDLE)

    def test_no_gpio_until_explicit_request(self):
        self.library.lcd_gpio_open.assert_not_called()
        self.request()
        self.library.lcd_gpio_open.assert_called_once_with(b'/fake')

    def test_reject_other_defaults_or_request_type(self):
        for consumer, kind, defaults in [('wrong', 3, display.IDLE),
                                          ('ventuno-lcd', 1, display.IDLE),
                                          ('ventuno-lcd', 3, (0, 0, 0, 0, 0))]:
            with self.assertRaises(ValueError):
                self.lines.request(consumer=consumer, type=kind, default_vals=defaults)
        self.library.lcd_gpio_open.assert_not_called()

    def test_cs_stays_low_across_chunks_with_bounded_c_calls(self):
        self.request()
        self.lines.transfer(1, [b'x' * 9000, b'y' * 4])
        lengths = [c.args[2] for c in self.library.lcd_gpio_write.call_args_list]
        self.assertEqual(lengths, [4096, 4096, 808, 4])
        sets = [c.args[1:] for c in self.library.lcd_gpio_set.call_args_list]
        self.assertEqual(sets, [(31, 28), (4, 0), (3, 0), (4, 4)])

    def test_failed_native_write_deasserts_cs_and_propagates(self):
        self.request()
        self.library.lcd_gpio_write.return_value = -1
        ctypes.set_errno(errno.EIO)
        with self.assertRaises(OSError) as error:
            self.lines.transfer(0, [b'bad'])
        self.assertEqual(error.exception.errno, errno.EIO)
        self.assertEqual([c.args[1:] for c in self.library.lcd_gpio_set.call_args_list][-2:],
                         [(3, 0), (4, 4)])

    def test_generator_failure_and_clock_cleanup_failure_still_try_cs_high(self):
        self.request()
        def broken():
            yield b'x'
            raise ValueError('broken input')
        with self.assertRaisesRegex(ValueError, 'broken input'):
            self.lines.transfer(1, broken())
        self.library.lcd_gpio_set.assert_called_with(17, 4, 4)
        self.library.lcd_gpio_set.side_effect = [0, 0, -1, 0]
        ctypes.set_errno(errno.EIO)
        with self.assertRaises(OSError):
            self.lines.transfer(1, [])
        self.library.lcd_gpio_set.assert_called_with(17, 4, 4)

    def test_release_closes_handle_once(self):
        self.request()
        with patch.object(native.os, 'close') as close:
            self.lines.release()
            self.lines.release()
        close.assert_called_once_with(17)
        with self.assertRaises(RuntimeError):
            self.lines.set_values(display.IDLE)

    def test_busy_request_fails_without_retry_or_fallback(self):
        ctypes.set_errno(errno.EBUSY)
        self.library.lcd_gpio_open.return_value = -1
        with self.assertRaises(OSError) as error:
            self.request()
        self.assertEqual(error.exception.errno, errno.EBUSY)
        self.assertIsNone(self.lines.fd)
        self.assertEqual(self.library.lcd_gpio_open.call_count, 1)


class NativeIntegrationTests(unittest.TestCase):
    def test_boot_safety_refuses_before_native_constructor(self):
        chip = FakeChip()
        with patch.object(display, 'find_chip', return_value=(FakeGpiod, chip, '/fake')), \
             patch.object(display, 'verify_direct_header', side_effect=RuntimeError('unsafe')), \
             patch.object(display, 'NativeLines') as constructor:
            with self.assertRaisesRegex(RuntimeError, 'unsafe'):
                display.GPIOBus(backend='native')
        constructor.assert_not_called()
        self.assertTrue(chip.closed)

    def test_native_transfer_and_cleanup_use_single_verified_owner(self):
        chip = FakeChip()
        lines = MagicMock()
        with patch.object(display, 'find_chip', return_value=(FakeGpiod, chip, '/fake')), \
             patch.object(display, 'verify_direct_header') as safety, \
             patch.object(display, 'NativeLines', return_value=lines):
            bus = display.GPIOBus(backend='native')
            safety.assert_called_once_with(chip)
            lines.request.assert_called_once_with(consumer='ventuno-lcd', type=3,
                                                  default_vals=display.IDLE)
            data = [b'hello']
            bus.transfer(1, data)
            lines.transfer.assert_called_once_with(1, data)
            bus.close()
        lines.release.assert_called_once()
        self.assertTrue(chip.closed)

    def test_cancellation_just_after_acquisition_releases_lines(self):
        chip = FakeChip()
        lines = MagicMock()
        lines.request.side_effect = KeyboardInterrupt
        with patch.object(display, 'find_chip', return_value=(FakeGpiod, chip, '/fake')), \
             patch.object(display, 'verify_direct_header'), \
             patch.object(display, 'NativeLines', return_value=lines):
            with self.assertRaises(KeyboardInterrupt):
                display.GPIOBus(backend='native')
        lines.release.assert_called_once()
        self.assertTrue(chip.closed)

    def test_native_request_error_closes_chip_without_python_fallback(self):
        chip = FakeChip()
        lines = MagicMock()
        lines.request.side_effect = OSError(errno.EBUSY, 'busy')
        with patch.object(display, 'find_chip', return_value=(FakeGpiod, chip, '/fake')), \
             patch.object(display, 'verify_direct_header'), \
             patch.object(display, 'NativeLines', return_value=lines):
            with self.assertRaises(OSError):
                display.GPIOBus(backend='native')
        self.assertIsNone(chip.lines.request_args)
        self.assertTrue(chip.closed)


if __name__ == '__main__':
    unittest.main()
