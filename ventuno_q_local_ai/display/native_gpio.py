"""Optional native edge loop; boot safety and ownership remain in display.py."""
import ctypes
import os
from pathlib import Path

LIBRARY = Path(__file__).resolve().parent / 'native' / 'libventuno_gpio.so'
MAX_BYTES = 4096


def load_library():
    library = ctypes.CDLL(str(LIBRARY), use_errno=True)
    for name, result, arguments in (
        ('lcd_gpio_abi', ctypes.c_int, []),
        ('lcd_gpio_open', ctypes.c_int, [ctypes.c_char_p]),
        ('lcd_gpio_set', ctypes.c_int, [ctypes.c_int, ctypes.c_uint, ctypes.c_uint]),
        ('lcd_gpio_write', ctypes.c_int, [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t]),
    ):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    if library.lcd_gpio_abi() != 1:
        raise RuntimeError('Unsupported native LCD writer ABI')
    return library


def checked(result):
    if result < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return result


class NativeLines:
    """Fixed five-pin GPIO-v2 request; never opens without explicit request()."""
    def __init__(self, path):
        self.path = path
        self.library = load_library()  # Validate/load before touching GPIO.
        self.fd = None

    def request(self, *, consumer, type, default_vals):
        if type != 3 or consumer != 'ventuno-lcd' or tuple(default_vals) != (0, 0, 1, 1, 1):
            raise ValueError('Native LCD writer only accepts its fixed safe defaults')
        if self.fd is not None:
            raise RuntimeError('LCD GPIO already requested')
        self.fd = checked(self.library.lcd_gpio_open(os.fsencode(self.path)))

    def set_values(self, values):
        if len(values) != 5 or any(value not in (0, 1) for value in values):
            raise ValueError('Expected five binary LCD GPIO values')
        bits = sum(value << i for i, value in enumerate(values))
        self.set_mask(31, bits)

    def set_mask(self, mask, bits):
        if self.fd is None:
            raise RuntimeError('LCD GPIO not requested')
        checked(self.library.lcd_gpio_set(self.fd, mask, bits))

    def transfer(self, dc, chunks):
        if dc not in (0, 1):
            raise ValueError('D/C must be binary')
        self.set_values((0, 0, 1, dc, 1))
        try:
            self.set_mask(4, 0)  # CS low for the entire generator, not per row.
            for chunk in chunks:
                data = bytes(chunk)
                # Bound time in C so Python signals can cancel between blocks.
                for offset in range(0, len(data), MAX_BYTES):
                    block = data[offset:offset + MAX_BYTES]
                    checked(self.library.lcd_gpio_write(self.fd, block, len(block)))
        finally:
            # Always attempt CS high even if returning clock/data low fails.
            try:
                self.set_mask(3, 0)
            finally:
                self.set_mask(4, 4)

    def release(self):
        if self.fd is not None:
            fd, self.fd = self.fd, None
            os.close(fd)
