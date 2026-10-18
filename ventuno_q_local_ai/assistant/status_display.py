"""Single-owner, separate-process LCD UI. No GPIO without explicit --display."""
from functools import lru_cache
import json
import multiprocessing as mp
from pathlib import Path
import signal
import sys
import time

from caption_page import CaptionPage, COLUMNS, ROWS

BG = '#101c22'
PAPER = '#f4f1e8'
MUTED = '#9aaead'
ACCENT = '#c6dc99'
CAPTION_YS = (102, 158)
CAPTION_Y = CAPTION_YS[0]  # Compatibility for single-row preview/test callers.
TEAL = '#659b9e'
RAIL = '#304c52'
FONT_DIR = Path(__file__).resolve().parent / 'fonts'


@lru_cache(maxsize=8)
def font(name, size):
    from PIL import ImageFont
    # Bundle the board's existing fonts (and license) for identical previews/tests.
    # Fail visibly in the worker rather than silently showing unreadably tiny text.
    return ImageFont.truetype(str(FONT_DIR / name), size)


def active_state(state):
    """Active means the capture session is on, not that speech was detected."""
    return (state.casefold().startswith(('active', 'listening'))
            and 'microphone off' not in state.casefold())


def header_ornament():
    """A static signal/circuit emblem, not a voice-level meter."""
    from PIL import Image, ImageDraw
    tile = Image.new('RGB', (112, 32), BG)
    draw = ImageDraw.Draw(tile)
    draw.arc((2, 4, 24, 26), 35, 325, fill=ACCENT, width=2)
    draw.arc((8, 10, 18, 20), 35, 325, fill=TEAL, width=2)
    draw.ellipse((12, 14, 14, 16), fill=PAPER)
    draw.line(((32, 16), (48, 16), (55, 9), (87, 9)), fill=RAIL)
    draw.ellipse((85, 7, 89, 11), fill=TEAL)
    return tile


def caption_rows(snapshot):
    from PIL import Image, ImageDraw
    captions = snapshot[3] if len(snapshot) > 3 else None
    if captions is None:
        # Compatibility for the separate, slower Whisper mode.
        captions = CaptionPage().update(snapshot[2])
    captions = (list(captions or []) + [''] * ROWS)[:ROWS]
    active = active_state(snapshot[0])
    badge = Image.new('RGB', (440, 32), BG)
    badge.paste(header_ornament(), (0, 0))  # Exactly matches the static background.
    draw = ImageDraw.Draw(badge)
    label = 'Active' if active else 'Inactive'
    status_font = font('DejaVuSans.ttf', 16)
    dot = int(438 - draw.textlength(label, font=status_font) - 16)
    draw.ellipse((dot, 12, dot + 6, 18), fill=ACCENT if active else MUTED)
    draw.text((438, 22), label, font=status_font,
              fill=PAPER if active else MUTED, anchor='rs')
    rows = [(20, badge)]
    for y, text in zip(CAPTION_YS, captions):
        tile = Image.new('RGB', (440, 52), BG)
        ImageDraw.Draw(tile).text((2, 38), str(text)[:COLUMNS],
                                  font=font('DejaVuSansMono-Bold.ttf', 34),
                                  fill=PAPER, anchor='ls')
        rows.append((y, tile))
    return rows


def dirty_boxes(previous, target, *, columns=False):
    """Crop differences, optionally in character-width strips, left to right.

    A wide RGB rectangle scans top-to-bottom on this controller. Narrow strips
    avoid that line-wide wipe without extra animation frames or blanking first.
    """
    from PIL import ImageChops
    difference = ImageChops.difference(previous, target)
    if not columns:
        box = difference.getbbox()
        return [box] if box else []
    advance = font('DejaVuSansMono-Bold.ttf', 34).getlength('M')
    edges = [0] + [2 + round(i * advance) for i in range(COLUMNS + 1)] + [target.width]
    boxes = []
    for left, right in zip(edges, edges[1:]):
        box = difference.crop((left, 0, right, target.height)).getbbox()
        if box:
            boxes.append((left + box[0], box[1], left + box[2], box[3]))
    return boxes


def lines(text, font, width, count):
    """Pixel-width wrapping, including long words; bounded and visibly truncated."""
    from PIL import Image, ImageDraw
    draw = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    text = ' '.join(text.split())
    result = []
    while text and len(result) < count:
        end = 1
        while end <= len(text) and draw.textlength(text[:end], font=font) <= width:
            end += 1
        end = max(1, end - 1)
        if end < len(text) and ' ' in text[:end]:
            end = text.rfind(' ', 0, end) or end
        result.append(text[:end])
        text = text[end:].lstrip()
    if text and result:
        last = result[-1]
        while last and draw.textlength(last + '...', font=font) > width:
            last = last[:-1]
        result[-1] = last + '...'
    return result + [''] * (count - len(result))


def render_rows(snapshot, transcript_only=False):
    if transcript_only:
        return caption_rows(snapshot)
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype('DejaVuSans.ttf', 18)
    except OSError:
        font = ImageFont.load_default()
    state, prompt, response = snapshot[:3]
    body_font = font
    body = lines(response, font, 436, 6)
    strings = lines(state, font, 436, 1) + lines(prompt, font, 436, 2) + body
    ys = [56, 102, 124, 174, 196, 218, 240, 262, 284]
    rows = []
    for i, (text, y) in enumerate(zip(strings, ys)):
        tile = Image.new('RGB', (440, 22), BG)
        ImageDraw.Draw(tile).text((0, 0), text, font=body_font if i >= 3 else font,
                                  fill='#22d3ee' if i == 0 else 'white')
        rows.append((y, tile))
    return rows


def background(transcript_only=False):
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new('RGB', (480, 320), BG)
    draw = ImageDraw.Draw(image)
    if transcript_only:
        # Static signal-frame decoration. All caption tiles remain clear of it.
        image.paste(header_ornament(), (20, 20))
        for corner, color in (
            (((10, 98), (10, 82), (46, 82)), ACCENT),
            (((434, 82), (469, 82), (469, 98)), TEAL),
            (((10, 224), (10, 240), (46, 240)), TEAL),
            (((434, 240), (469, 240), (469, 224)), ACCENT),
        ):
            draw.line(corner, fill=color, width=2)
        for x in (10, 469):
            draw.line((x, 116, x, 208), fill=RAIL)
            for y in range(120, 209, 22):
                draw.line((x - 2, y, x + 2, y), fill=TEAL)
        draw.line(((22, 273), (184, 273), (196, 285),
                   (360, 285), (372, 273), (457, 273)), fill=RAIL)
        draw.line((196, 285, 230, 285), fill=ACCENT, width=2)
        for x in (22, 457):
            draw.ellipse((x - 2, 271, x + 2, 275), fill=TEAL)
        for x in range(24, 65, 8):
            draw.line((x, 283, x + 3, 283), fill=RAIL)
        for x in range(440, 465, 8):
            for y in (64, 70):
                draw.point((x, y), fill=TEAL)
        draw.line((416, 293, 430, 293), fill='#bfa37c', width=2)
        draw.line((435, 293, 441, 293), fill=RAIL, width=2)
        return image
    try:
        font = ImageFont.truetype('DejaVuSans.ttf', 20)
    except OSError:
        font = ImageFont.load_default()
    draw.text((20, 14), 'VENTUNO Q | LOCAL AI', font=font, fill='white')
    draw.text((20, 80), 'YOU', fill='#94a3b8')
    draw.text((20, 152), 'ASSISTANT (full reply in terminal)', fill='#94a3b8')
    draw.rectangle((0, 0, 479, 319), outline='#22d3ee', width=2)
    return image


def preview(snapshot, transcript_only=True):
    """Exact 480x320 software composite; never opens GPIO."""
    image = background(transcript_only)
    for y, tile in render_rows(snapshot, transcript_only):
        image.paste(tile, (20, y))
    return image


def display_snapshot(payload, now=None):
    """Apply a producer's monotonic expiry, even with no further IPC messages.

    The worker also enforces it during startup and the final shutdown drain, so
    neither an old mailbox value nor process exit can strand stale words onscreen.
    Legacy callers without a deadline retain their existing behavior.
    """
    snapshot = json.loads(payload) if payload else ['Inactive', '', '']
    now = time.monotonic() if now is None else now
    pending = False
    if len(snapshot) > 4 and snapshot[4] is not None:
        if now >= snapshot[4]:
            snapshot[3] = [''] * ROWS
        else:
            pending = bool(snapshot[3] and any(snapshot[3]))
    return snapshot, pending


def worker(updates, stop, driver_dir, transcript_only=False):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    def terminate(*_):
        raise SystemExit()
    signal.signal(signal.SIGTERM, terminate)
    sys.path.insert(0, str(driver_dir))
    try:
        from display import connected_display
        # Keep initial scanout hidden. No visible full-screen top-to-bottom wipe.
        # This still uses the driver's normal reset and every boot-safety check.
        options = {'blank': True} if transcript_only else {}
        # Validate fonts/rendering before resetting or claiming any GPIO.
        snapshot, _ = display_snapshot(updates.value)
        last_snapshot = snapshot
        previous = dict(render_rows(snapshot, transcript_only))
        initial = background(transcript_only)
        for y, tile in previous.items():
            initial.paste(tile, (20, y))
        with connected_display(**options) as lcd:
            backend = getattr(getattr(lcd, 'bus', None), 'backend', 'external')
            print(f'[display] Transfer backend: {backend}.', file=sys.stderr, flush=True)
            started = time.monotonic()
            # The diff cache exactly matches the actual first frame, including status.
            lcd.show(initial)  # One hidden initialization; ASR never waits.
            if transcript_only:
                # Speech may have advanced during initialization. Catch up once
                # while still blank, then reveal one fully composed snapshot.
                snapshot, _ = display_snapshot(updates.value)
                last_snapshot = snapshot
                for y, tile in render_rows(snapshot, True):
                    for box in dirty_boxes(previous[y], tile, columns=y in CAPTION_YS):
                        lcd.show(tile.crop(box), x=20 + box[0], y=y + box[1])
                    previous[y] = tile
                lcd.set_visible(True)
            print(f'[display] Initial frame sent ({time.monotonic() - started:.3f}s).',
                  file=sys.stderr, flush=True)
            last_draw = time.monotonic()
            while True:
                payload = updates.value
                snapshot, pending_expiry = display_snapshot(payload)
                if snapshot == last_snapshot:
                    if stop.is_set() and not pending_expiry:
                        break
                    time.sleep(.05)
                    continue
                # Cap only LCD rendering, never capture or recognition. Coalesce tiny
                # hypothesis revisions instead of constantly repainting the panel.
                if transcript_only and not stop.is_set() and time.monotonic() - last_draw < .25:
                    time.sleep(.025)
                    continue
                # Finish this small, immutable snapshot before taking the newest one.
                # Restarting at row zero on every partial caused starvation/mixed rows.
                for y, tile in render_rows(snapshot, transcript_only):
                    for box in dirty_boxes(previous[y], tile,
                                           columns=transcript_only and y in CAPTION_YS):
                        lcd.show(tile.crop(box), x=20 + box[0], y=y + box[1])
                    previous[y] = tile
                last_snapshot = snapshot
                last_draw = time.monotonic()
                if stop.is_set() and updates.value == payload and not pending_expiry:
                    break
                time.sleep(.02 if transcript_only else .2)
    except Exception as exc:
        print(f'[display unavailable] {exc}; terminal remains usable.',
              file=sys.stderr, flush=True)


class StatusDisplay:
    def __init__(self, enabled=False, driver_dir=None, transcript_only=False):
        self.process = None
        self.transcript_only = transcript_only
        if enabled:
            ctx = mp.get_context('spawn')
            self.updates = ctx.Array('c', 32768)
            self.stop = ctx.Event()
            driver_dir = driver_dir or Path.home() / 'ventuno-display'
            self.process = ctx.Process(target=worker,
                                       args=(self.updates, self.stop, driver_dir, transcript_only))
            self.process.start()
            print('[display] Starting LCD worker; terminal status is immediate.',
                  file=sys.stderr, flush=True)

    def require_alive(self):
        """Unattended continuous captions cannot silently fall back to headless capture."""
        if self.process is None or not self.process.is_alive():
            raise RuntimeError('Required LCD worker stopped; stopping microphone capture.')

    def update(self, state, prompt='', response='', *, caption_lines=None, caption_deadline=None):
        if self.process is None or not self.process.is_alive():
            return
        # Coalesce: never wait for the slow panel or retain a backlog of tokens.
        item = (state[:80], prompt[:1000], response[:3000])
        if caption_lines is not None or caption_deadline is not None:
            item += ([str(line)[:COLUMNS] for line in (caption_lines or [])[:ROWS]],)
        if caption_deadline is not None:
            item += (float(caption_deadline),)
        self.updates.value = json.dumps(item, ensure_ascii=False).encode('utf-8')

    def close(self):
        if self.process is not None:
            if self.transcript_only:
                # Also cover callers exiting without publishing a final status.
                item = json.loads(self.updates.value) if self.updates.value else ['', '', '']
                item[0] = 'Inactive'
                self.updates.value = json.dumps(item, ensure_ascii=False).encode('utf-8')
            self.stop.set()
            print('[display] Finishing last partial update and releasing GPIO...',
                  file=sys.stderr, flush=True)
            self.process.join(40)
            if self.process.is_alive():
                print('[display] Final update timed out; cancelling transfer.', file=sys.stderr)
                self.process.terminate()  # SIGTERM unwinds the GPIO context.
                self.process.join(5)
            if self.process.is_alive():
                print('[display] Forced stop; final image and graceful GPIO cleanup unconfirmed.',
                      file=sys.stderr)
                self.process.kill()
                self.process.join()
            self.process = None
