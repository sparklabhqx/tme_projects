import contextlib
import io
import json
import queue
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageChops

import assistant as core
from caption_page import CaptionPage
import status_display as ui
import word_transcribe as words


class IdlePageTests(unittest.TestCase):
    def test_clear_once_at_exactly_four_seconds(self):
        page = CaptionPage()
        page.update('hello', now=10)
        self.assertEqual(page.deadline, 14)
        self.assertFalse(page.expire(13.999))
        self.assertEqual(page.visible, ['hello', ''])
        self.assertTrue(page.expire(14))
        self.assertEqual(page.visible, ['', ''])
        self.assertIsNone(page.deadline)
        self.assertFalse(page.expire(100))

    def test_unchanged_partials_final_and_empty_events_do_not_extend_timer(self):
        page = CaptionPage()
        page.update('hello', now=0)
        page.update('hello', now=2)
        page.update('hello', True, now=3)
        page.update('', True, now=3.9)
        self.assertEqual(page.deadline, 4)
        self.assertTrue(page.expire(4))

    def test_new_words_or_real_correction_restart_timer(self):
        page = CaptionPage()
        page.update('two plus free', now=0)
        page.update('two plus three', True, now=3)
        self.assertEqual(page.deadline, 7)
        self.assertFalse(page.expire(6.999))
        self.assertTrue(page.expire(7))

    def test_late_identical_final_cannot_resurrect_cleared_partial(self):
        page = CaptionPage()
        page.update('old words', now=0)
        self.assertTrue(page.expire(4))
        self.assertEqual(page.update('old words', now=4.1), ['', ''])
        self.assertEqual(page.update('old words', True, now=4.2), ['', ''])
        self.assertIsNone(page.deadline)
        self.assertEqual(page.update('fresh', now=5), ['fresh', ''])

    def test_next_utterance_does_not_restore_old_context(self):
        page = CaptionPage()
        page.update('previous sentence', True, now=0)
        self.assertEqual(page.update('fresh', now=5), ['fresh', ''])
        self.assertEqual(page.deadline, 9)

    def test_genuinely_repeated_speech_counts_as_new_activity(self):
        page = CaptionPage()
        page.update('yes', True, now=0)
        page.expire(4)
        self.assertEqual(page.update('yes', now=5), ['yes', ''])
        self.assertEqual(page.deadline, 9)

    def test_progress_with_same_clipped_viewport_still_counts(self):
        page = CaptionPage(columns=3)
        page.update('ha ha', now=0)
        before = page.visible.copy()
        page.update('ha ha ha', now=3)
        self.assertEqual(page.visible, before)
        self.assertEqual(page.deadline, 7)

    def test_blank_screen_has_no_expiry_or_redraw(self):
        page = CaptionPage()
        self.assertIsNone(page.deadline)
        self.assertFalse(page.expire(100))


class DeadlineWorkerTests(unittest.TestCase):
    def test_expiry_changes_only_caption_not_indicator_or_raw_mailbox(self):
        raw = json.dumps(['Active', '', '', ['caption', 'second row'], 14]).encode()
        before, pending = ui.display_snapshot(raw, 13.999)
        after, expired_pending = ui.display_snapshot(raw, 14)
        self.assertTrue(pending)
        self.assertFalse(expired_pending)
        self.assertEqual(after[0], 'Active')
        self.assertEqual(after[3], ['', ''])
        self.assertEqual(json.loads(raw)[3], ['caption', 'second row'])
        box = ImageChops.difference(ui.preview(before), ui.preview(after)).getbbox()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box[1], ui.CAPTION_Y)
        self.assertLess(box[3], ui.CAPTION_YS[-1] + 52)

    def test_deadline_is_serialized_and_preserved_during_close(self):
        display = ui.StatusDisplay(False, transcript_only=True)
        display.process = MagicMock()
        display.process.is_alive.return_value = True
        display.updates = SimpleNamespace(value=b'')
        display.stop = threading.Event()
        display.update('Active', caption_lines=['caption', 'second'], caption_deadline=14)
        self.assertEqual(json.loads(display.updates.value),
                         ['Active', '', '', ['caption', 'second'], 14])
        display.process.is_alive.return_value = False
        display.close()
        self.assertTrue(display.stop.is_set())
        self.assertEqual(json.loads(display.updates.value),
                         ['Inactive', '', '', ['caption', 'second'], 14])

    def test_legacy_snapshots_do_not_gain_an_unrequested_deadline(self):
        raw = json.dumps(['Active', '', '', ['caption']]).encode()
        result, pending = ui.display_snapshot(raw, 100000)
        self.assertEqual(result[3], ['caption'])
        self.assertFalse(pending)

    def test_worker_clears_after_stop_without_further_mailbox_updates(self):
        updates = SimpleNamespace(value=json.dumps(
            ['Inactive', '', '', ['caption', 'second row'], time.monotonic() + .15]).encode())
        stop = threading.Event()
        stop.set()
        canvas = Image.new('RGB', (480, 320))
        calls = []

        class LCD:
            def show(self, image, x=0, y=0):
                canvas.paste(image, (x, y))
                calls.append((x, y, image.size))
            def set_visible(self, value):
                assert value is True

        @contextlib.contextmanager
        def connected_display(**kwargs):
            yield LCD()

        start = time.monotonic()
        with patch.dict('sys.modules', {'display': SimpleNamespace(connected_display=connected_display)}), \
             patch.object(ui.signal, 'signal'), patch.object(ui.sys, 'path', list(ui.sys.path)):
            ui.worker(updates, stop, '/not-hardware', True)
        self.assertGreaterEqual(time.monotonic() - start, .1)
        expected = ui.preview(['Inactive', '', '', ['', '']])
        self.assertIsNone(ImageChops.difference(canvas, expected).getbbox())
        self.assertEqual(sum(size == (480, 320) for _, _, size in calls), 1)
        self.assertTrue(all(y >= ui.CAPTION_Y and size[0] <= 21 for _, y, size in calls[1:]))


class WordLoopIdleTests(unittest.TestCase):
    def run_words(self, capture, decoder, clock):
        output = io.StringIO()
        with patch.object(words, 'RawCapture', return_value=capture), \
             patch.object(words, 'Recognizer') as factory, \
             patch.object(words, 'StatusDisplay') as ui_factory, \
             patch.object(core, 'check_usb_source'), \
             patch.object(core, 'session_lock', return_value=contextlib.nullcontext()), \
             patch.object(core, 'status') as status, \
             patch.object(time, 'monotonic', side_effect=lambda: clock[0]), \
             contextlib.redirect_stdout(output):
            factory.return_value.__enter__.return_value = decoder
            words.run(60, False)
        return ui_factory.return_value, status, output.getvalue()

    def test_repeated_partials_clear_and_terminal_finals_still_print(self):
        clock = [0]
        capture = MagicMock()
        capture.done = threading.Event()
        capture.done.set()
        capture.error, capture.dropped = None, 0
        capture.items = queue.Queue()
        for _ in range(5):
            capture.items.put((0, b'\0' * 3200))
        events = iter([(0, False, 'hello'), (3.9, False, 'hello'),
                       (4, False, 'hello'), (4.1, True, 'hello'), (5, False, 'fresh')])
        decoder = MagicMock()
        def feed(pcm):
            clock[0], final, text = next(events)
            return final, text
        decoder.feed.side_effect = feed
        decoder.finish.return_value = 'fresh'
        display, status, output = self.run_words(capture, decoder, clock)
        self.assertEqual(output.splitlines(), ['[partial] hello', '[final] hello',
                                               '[partial] fresh', '[final] fresh'])
        rows = [c.kwargs['caption_lines'] for c in display.update.call_args_list
                if 'caption_lines' in c.kwargs]
        self.assertEqual(rows, [['hello', ''], ['', ''], ['', ''],
                                ['fresh', ''], ['fresh', ''], ['fresh', '']])
        status.assert_any_call('Caption cleared after 4s without new transcription')
        decoder.reset.assert_not_called()
        self.assertEqual(display.update.call_args.kwargs['caption_deadline'], 9)

    def test_empty_queue_still_expires_caption_while_capture_active(self):
        clock = [0]
        capture = MagicMock()
        capture.done = threading.Event()
        capture.error, capture.dropped = None, 0
        capture.items.empty.return_value = True
        count = [0]
        def get(timeout):
            count[0] += 1
            if count[0] == 1:
                return 0, b'\0' * 3200
            if count[0] == 2:
                clock[0] = 4.1
            else:
                capture.done.set()
            raise queue.Empty
        capture.items.get.side_effect = get
        decoder = MagicMock()
        decoder.feed.return_value = (False, 'hello')
        decoder.finish.return_value = ''
        display, status, output = self.run_words(capture, decoder, clock)
        self.assertTrue(any(c.args == ('Active',) and c.kwargs.get('caption_lines') == ['', '']
                            for c in display.update.call_args_list))
        self.assertEqual(output, '[partial] hello\n')
        decoder.reset.assert_not_called()
        capture.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
