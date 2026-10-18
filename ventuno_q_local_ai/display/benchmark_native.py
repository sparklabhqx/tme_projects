"""Explicit bounded GPIO timing test; CS stays HIGH, so no LCD data is sent."""
import argparse
import json
import statistics
import time

from display import GPIOBus, IDLE, byte_states, check
from native_gpio import checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--drive', action='store_true')
    args = parser.parse_args()
    if not args.drive:
        parser.error('Requires --drive, an idle LCD and the normal boot-safety checks')
    check()
    data = bytes(range(256)) * 16  # 4096 bytes / 65536 edges, three repeats/backend.
    patterns = [tuple((v[0], v[1], 1, v[3], v[4]) for v in byte_states(b, 1))
                for b in range(256)]
    results = {}
    for backend in ('python', 'native'):
        bus = GPIOBus(backend=backend)
        try:
            times = []
            for _ in range(3):
                bus.lines.set_values(IDLE)  # CS remains high throughout each run.
                start = time.perf_counter()
                if bus.native:
                    checked(bus.lines.library.lcd_gpio_write(bus.lines.fd, data, len(data)))
                else:
                    set_values = bus.lines.set_values
                    for byte in data:
                        for state in patterns[byte]:
                            set_values(state)
                times.append(time.perf_counter() - start)
            median = statistics.median(times)
            results[backend] = {'bytes': len(data), 'seconds': times,
                                'median_seconds': median,
                                'projected_430x34_seconds': median * (430 * 34 * 2 / len(data))}
        finally:
            bus.close()
    results['speedup'] = results['python']['median_seconds'] / results['native']['median_seconds']
    print(json.dumps(results, indent=2))
    check()


if __name__ == '__main__':
    main()
