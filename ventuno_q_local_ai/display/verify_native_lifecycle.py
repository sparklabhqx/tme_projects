"""Explicit CS-high native ownership/cancellation probe; never sends LCD data."""
import argparse
import errno
from pathlib import Path
import select
import subprocess
import sys
import time

import display


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--drive', action='store_true')
    if not parser.parse_args().drive:
        parser.error('Requires --drive and an idle display')
    display.check()
    bus = display.GPIOBus(backend='native')
    try:
        try:
            second = display.GPIOBus(backend='native')
        except OSError as exc:
            assert exc.errno == errno.EBUSY, exc
            print('Kernel concurrent-owner refusal: PASS')
        else:
            second.close()
            raise AssertionError('Concurrent ownership accepted')
    finally:
        bus.close()
    script = '''import signal
import display
from native_gpio import checked
def stop(*_):
    raise SystemExit(130)
signal.signal(signal.SIGTERM, stop)
bus = display.GPIOBus(backend='native')
try:
    print('READY', flush=True)
    data = bytes(range(256)) * 16
    while True:
        checked(bus.lines.library.lcd_gpio_write(bus.lines.fd, data, len(data)))
finally:
    bus.close()
'''
    child = subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.PIPE,
                             text=True, cwd=Path(__file__).resolve().parent)
    try:
        assert select.select([child.stdout], [], [], 5)[0], 'Native writer startup timeout'
        assert child.stdout.readline().strip() == 'READY'
        time.sleep(.15)
        start = time.monotonic()
        child.terminate()
        assert child.wait(timeout=5) == 130
        print(f'Native transfer SIGTERM cleanup: PASS ({time.monotonic()-start:.3f}s)')
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        child.stdout.close()
    display.check()


if __name__ == '__main__':
    main()
