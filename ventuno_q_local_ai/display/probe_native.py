"""Explicit synthetic LCD transfer probe. No microphone, ASR, or network calls."""
import argparse
import json
from pathlib import Path
import sys
import time

from display import connected_display, check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--drive', action='store_true')
    parser.add_argument('--assistant-dir', type=Path, default=Path.home() / 'ventuno-assistant')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not args.drive:
        parser.error('Requires --drive and an idle display')
    if args.output.exists():
        parser.error('Refusing to overwrite an existing result file')
    sys.path.insert(0, str(args.assistant_dir))
    from status_display import CAPTION_Y, dirty_boxes, preview, render_rows
    from assistant import session_lock
    results = {'backend': 'native-v2', 'synthetic_only': True, 'updates': []}
    snapshots = [('Inactive', '', '', [text]) for text in
                 ('one two three four go', 'two three four go now', 'ready for live words')]
    with session_lock():
        check()
        with connected_display(blank=True, backend='native') as lcd:
            start = time.perf_counter()
            lcd.show(preview(snapshots[0]))
            results['full_frame_seconds'] = time.perf_counter() - start
            previous = dict(render_rows(snapshots[0], True))
            lcd.set_visible(True)
            for snapshot in snapshots[1:]:
                time.sleep(.5)
                operations = []
                for y, tile in render_rows(snapshot, True):
                    for box in dirty_boxes(previous[y], tile, columns=y == CAPTION_Y):
                        operations.append((tile.crop(box), 20 + box[0], y + box[1]))
                    previous[y] = tile
                start = time.perf_counter()
                for tile, x, y in operations:
                    lcd.show(tile, x=x, y=y)
                results['updates'].append({
                    'rectangles': len(operations),
                    'pixels': sum(tile.width * tile.height for tile, _, _ in operations),
                    'seconds': time.perf_counter() - start,
                })
        check()
    with args.output.open('x') as out:
        json.dump(results, out, indent=2)
        out.write('\n')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
