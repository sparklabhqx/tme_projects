import contextlib
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops

from caption_page import CaptionPage, COLUMNS
import status_display as ui


def snapshot(text, state='Active'):
    return (state, '', '', [text])


def patches(a, b):
    before = dict(ui.render_rows(a, True))
    return [(y, box) for y, tile in ui.render_rows(b, True)
            for box in ui.dirty_boxes(before[y], tile, columns=y in ui.CAPTION_YS)]


class LegacyTapeTests(unittest.TestCase):
    # Keep the former one-line projection's regression coverage explicit.
    def test_append_in_place_until_full_then_clip_left(self):
        tape = CaptionPage(columns=10, rows=1)
        for text in ('one', 'one two', 'one two go', 'one two go three',
                     'one two go three four', 'one two go three four five'):
            self.assertEqual(tape.update(text), [text[-10:]])

    def test_utterance_boundary_continues_same_line(self):
        tape = CaptionPage(rows=1)
        tape.update('hello there', True)
        self.assertEqual(tape.update('and'), ['hello there and'])
        self.assertEqual(tape.update('and more'), ['hello there and more'])
        self.assertEqual(tape.update('and more words'), ['hello there and more words'[-COLUMNS:]])

    def test_final_neither_duplicates_nor_moves_partial(self):
        tape = CaptionPage(rows=1)
        before = tape.update('hello there')
        self.assertEqual(tape.update('hello there', True), before)
        self.assertEqual(tape.update(''), before)
        self.assertEqual(tape.update('', True), before)
        self.assertEqual(tape.update('next'), ['hello there next'])

    def test_correction_replaces_hypothesis_not_appends_it(self):
        tape = CaptionPage(rows=1)
        tape.update('said', True)
        tape.update('two plus free')
        self.assertEqual(tape.update('two plus three', True), ['said two plus three'])
        self.assertEqual(tape.update('again'), ['said two plus three again'[-COLUMNS:]])

    def test_correction_across_left_edge_uses_correct_new_tail(self):
        tape = CaptionPage(columns=10, rows=1)
        tape.update('earlier', True)
        tape.update('one two go three')
        self.assertEqual(tape.update('one'), ['earlier one'[-10:]])

    def test_empty_final_does_not_commit_uncertain_text(self):
        tape = CaptionPage(rows=1)
        tape.update('finished', True)
        before = tape.update('uncertain')
        self.assertEqual(tape.update('', True), before)
        self.assertEqual(tape.update('next'), ['finished next'])

    def test_real_retraction_restores_committed_tail(self):
        tape = CaptionPage(rows=1)
        tape.update('earlier', True)
        tape.update('mistake')
        self.assertEqual(tape.update(''), ['earlier'])
        self.assertEqual(tape.update('correct'), ['earlier correct'])

    def test_repeated_identical_utterance_is_not_deduplicated(self):
        tape = CaptionPage(rows=1)
        tape.update('yes', True)
        self.assertEqual(tape.update('yes'), ['yes yes'])
        self.assertEqual(tape.update('yes', True), ['yes yes'])

    def test_exact_fit_long_word_and_clipped_space(self):
        tape = CaptionPage(columns=5, rows=1)
        self.assertEqual(tape.update('abcde'), ['abcde'])
        self.assertEqual(tape.update('abcde fghi'), [' fghi'])
        self.assertEqual(tape.update('a' * 500 + 'last'), ['alast'])

    def test_state_is_bounded_over_many_finalized_utterances(self):
        tape = CaptionPage(rows=1)
        complete = ''
        for i in range(1000):
            text = f'word {i}'
            complete = (complete + ' ' + text).strip()
            self.assertEqual(tape.update(text, True), [complete[-COLUMNS:]])
            self.assertLessEqual(len(tape._committed), COLUMNS)

    def test_empty_start_whitespace_and_isolated_return(self):
        tape = CaptionPage(rows=1)
        self.assertEqual(tape.update(''), [''])
        self.assertEqual(tape.update('', True), [''])
        rows = tape.update('  hello\n  there\t')
        self.assertEqual(rows, ['hello there'])
        rows[0] = 'do not mutate'
        self.assertEqual(tape.visible, ['hello there'])

    def test_invalid_width(self):
        with self.assertRaises(ValueError):
            CaptionPage(columns=0)


class RenderingTests(unittest.TestCase):
    def test_append_touches_only_new_glyph_columns(self):
        changes = patches(snapshot('one'), snapshot('one two'))
        self.assertTrue(changes)
        self.assertTrue(all(y == ui.CAPTION_Y and box[0] > 65 for y, box in changes))
        self.assertTrue(all(box[2] - box[0] <= 21 for _, box in changes))
        area = sum((box[2] - box[0]) * (box[3] - box[1]) for _, box in changes)
        self.assertLess(area, 1600)

    def test_shift_is_narrow_left_to_right_not_a_wide_vertical_scan(self):
        a = snapshot('one two three four go')
        b = snapshot('two three four go now')
        changes = patches(a, b)
        self.assertGreater(len(changes), 10)
        self.assertEqual([box[0] for _, box in changes], sorted(box[0] for _, box in changes))
        self.assertTrue(all(box[2] - box[0] <= 21 for _, box in changes))
        self.assertTrue(all(y == ui.CAPTION_Y for y, _ in changes))
        self.assert_composes_exactly(a, b)

    def assert_composes_exactly(self, a, b):
        canvas = ui.preview(a)
        tiles = dict(ui.render_rows(b, True))
        for y, box in patches(a, b):
            canvas.paste(tiles[y].crop(box), (20 + box[0], y + box[1]))
        self.assertIsNone(ImageChops.difference(canvas, ui.preview(b)).getbbox())

    def test_shrinking_correction_and_blank_erase_old_pixels(self):
        self.assert_composes_exactly(snapshot('a very long phrase'), snapshot('short'))
        self.assert_composes_exactly(snapshot('a very long phrase'), snapshot(''))
        self.assert_composes_exactly(snapshot('j' * COLUMNS), snapshot('W' * COLUMNS))

    def test_finalization_no_pixels_change(self):
        tape = CaptionPage()
        before = ('Active', '', '', tape.update('hello there'))
        self.assertEqual(patches(before, ('Active', '', '', tape.update('hello there', True))), [])
        self.assertEqual(patches(before, ('Active', '', '', tape.update('', True))), [])

    def test_status_change_only_touches_top_right(self):
        changes = patches(snapshot('caption'), snapshot('caption', 'Inactive'))
        self.assertEqual(len(changes), 1)
        y, box = changes[0]
        self.assertEqual(y, 20)
        self.assertGreater(box[0] + 20, 350)
        self.assertLess(box[2] - box[0], 100)
        self.assertLess(box[3] - box[1], 20)

    def test_worst_case_glyph_bounds(self):
        for text in ('W' * COLUMNS, 'j' * COLUMNS, 'Agjpqy_ÅÉ', 'w' * 500):
            for y, tile in ui.render_rows(('Active', '', '', [text, text]), True):
                self.assertLessEqual(20 + tile.width, 480)
                self.assertLessEqual(y + tile.height, 320)
                box = ImageChops.difference(tile, Image.new('RGB', tile.size, ui.BG)).getbbox()
                self.assertIsNotNone(box)
                self.assertGreaterEqual(box[0], 1)
                self.assertLessEqual(box[2], 438)
                self.assertGreaterEqual(box[1], 1)
                self.assertLess(box[3], tile.height)
        self.assertLessEqual(ui.font('DejaVuSansMono-Bold.ttf', 34).getlength('W' * COLUMNS), 436)

    def test_leading_clipped_space_does_not_jitter(self):
        a = dict(ui.render_rows(snapshot(' word'), True))[ui.CAPTION_Y]
        b = dict(ui.render_rows(snapshot('word'), True))[ui.CAPTION_Y]
        self.assertIsNotNone(ImageChops.difference(a, b).getbbox())

    def test_two_lines_and_status_no_hidden_details(self):
        a = ('Listening', 'English | may revise', 'ignored details', ['live', 'second'])
        b = ('Active', 'CAPTURE no LLM', 'other hidden text', ['live', 'second'])
        self.assertIsNone(ImageChops.difference(ui.preview(a), ui.preview(b)).getbbox())
        self.assertEqual(ui.preview(a).size, (480, 320))
        self.assertEqual(len(ui.render_rows(a, True)), 3)

    def test_capture_status_is_not_a_voice_activity_animation(self):
        for state in ('Active', 'Listening | live words', 'Listening + transcribing'):
            self.assertTrue(ui.active_state(state))
        for state in ('Inactive', '', 'Ready', 'Finishing | microphone off', 'Stopped', 'Error'):
            self.assertFalse(ui.active_state(state))

    def test_whisper_compatibility(self):
        a = ('Listening', 'hidden labels', 'words ' * 30)
        b = ('Active', '', '', CaptionPage().update('words ' * 30))
        self.assertIsNone(ImageChops.difference(ui.preview(a), ui.preview(b)).getbbox())


class WorkerTests(unittest.TestCase):
    def run_worker(self, lcd, updates, stop):
        @contextlib.contextmanager
        def connected_display(*, blank=False):
            self.assertTrue(blank)
            yield lcd
        with patch.dict('sys.modules', {'display': SimpleNamespace(connected_display=connected_display)}), \
             patch.object(ui.signal, 'signal'), patch.object(ui.sys, 'path', list(ui.sys.path)):
            ui.worker(updates, stop, '/not-hardware', True)

    def test_immutable_target_finishes_when_mailbox_returns_to_old_snapshot(self):
        a = ('Active', '', '', ['old caption', 'old second row'])
        b = ('Active', '', '', ['new caption', 'new second row'])
        updates = SimpleNamespace(value=json.dumps(a).encode())
        stop = threading.Event()
        canvas = Image.new('RGB', (480, 320))
        calls, intermediate, timestamps = [], [], []
        forward = len(patches(a, b))
        revealed = []

        class LCD:
            def set_visible(self, value):
                revealed.append((value, time.monotonic()))
                updates.value = json.dumps(b).encode()

            def show(self, image, x=0, y=0):
                canvas.paste(image, (x, y))
                calls.append((x, y, image.size))
                timestamps.append(time.monotonic())
                if len(calls) == 2:
                    updates.value = json.dumps(a).encode()
                    stop.set()
                if len(calls) == 1 + forward:
                    intermediate.append(canvas.copy())

        self.run_worker(LCD(), updates, stop)
        self.assertEqual(len(calls), 1 + forward + len(patches(b, a)))
        self.assertEqual(len(revealed), 1)
        self.assertTrue(revealed[0][0])
        self.assertGreaterEqual(timestamps[1] - revealed[0][1], .25)
        self.assertEqual(calls[0], (0, 0, (480, 320)))
        self.assertTrue(all(w <= 21 for _, _, (w, h) in calls[1:]))
        self.assertIsNone(ImageChops.difference(intermediate[0], ui.preview(b)).getbbox())
        self.assertIsNone(ImageChops.difference(canvas, ui.preview(a)).getbbox())

    def test_initial_frame_hidden_and_newest_caption_completed_before_reveal(self):
        a, b = snapshot('old caption'), snapshot('newest caption')
        updates = SimpleNamespace(value=json.dumps(a).encode())
        stop = threading.Event()
        canvas = Image.new('RGB', (480, 320))
        events, revealed = [], []

        class LCD:
            def show(self, image, x=0, y=0):
                events.append('write')
                canvas.paste(image, (x, y))
                updates.value = json.dumps(b).encode()

            def set_visible(self, value):
                events.append(('visible', value))
                revealed.append(canvas.copy())
                stop.set()

        self.run_worker(LCD(), updates, stop)
        self.assertEqual(events[-1], ('visible', True))
        self.assertEqual(len(revealed), 1)
        self.assertIsNone(ImageChops.difference(revealed[0], ui.preview(b)).getbbox())

    def test_render_failure_never_claims_or_resets_gpio(self):
        entered = []
        @contextlib.contextmanager
        def connected_display(**kwargs):
            entered.append(True)
            yield None
        with patch.dict('sys.modules', {'display': SimpleNamespace(connected_display=connected_display)}), \
             patch.object(ui.signal, 'signal'), patch.object(ui.sys, 'path', list(ui.sys.path)), \
             patch.object(ui, 'font', side_effect=OSError('missing font')):
            ui.worker(SimpleNamespace(value=b''), threading.Event(), '/not-hardware', True)
        self.assertEqual(entered, [])

    def test_failed_initial_transfer_is_never_revealed(self):
        events = []
        class LCD:
            def show(self, *args, **kwargs):
                raise OSError('fake SPI failure')
            def set_visible(self, value):
                events.append(value)
        self.run_worker(LCD(), SimpleNamespace(value=b''), threading.Event())
        self.assertEqual(events, [])

    def test_real_spawn_shutdown_latest_mailbox_and_one_hidden_full_frame(self):
        with tempfile.TemporaryDirectory() as d:
            driver = Path(d) / 'display.py'
            driver.write_text('''from contextlib import contextmanager
from pathlib import Path
from PIL import Image
import time
canvas = Image.new('RGB', (480, 320))
class LCD:
    def show(self, image, x=0, y=0):
        time.sleep(.01)
        canvas.paste(image, (x, y))
        with Path(__file__).with_suffix('.log').open('a') as f:
            f.write(f'{x},{y},{image.size}\\n')
    def set_visible(self, value):
        assert value is True
        Path(__file__).with_suffix('.visible').touch()
@contextmanager
def connected_display(*, blank=False):
    assert blank
    try:
        yield LCD()
    finally:
        canvas.save(Path(__file__).with_suffix('.png'))
        Path(__file__).with_suffix('.closed').touch()
''')
            display = ui.StatusDisplay(True, Path(d), transcript_only=True)
            try:
                display.update('Active', caption_lines=['first', 'second'])
                deadline = time.monotonic() + 10
                while not driver.with_suffix('.visible').exists() and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(driver.with_suffix('.visible').exists())
                start = time.monotonic()
                for n in range(100):
                    display.update('Active', caption_lines=[f'caption {n}', f'lower {n}'])
                self.assertLess(time.monotonic() - start, .5)
            finally:
                display.close()
            display.close()  # idempotent
            self.assertTrue(driver.with_suffix('.closed').exists())
            expected = ui.preview(('Inactive', '', '', ['caption 99', 'lower 99']))
            with Image.open(driver.with_suffix('.png')) as actual:
                self.assertIsNone(ImageChops.difference(actual, expected).getbbox())
            log = driver.with_suffix('.log').read_text().splitlines()
            self.assertEqual(log.count('0,0,(480, 320)'), 1)
            self.assertLess(len(log), 50)  # Coalesced, not 100 queued caption targets.


if __name__ == '__main__':
    unittest.main()
