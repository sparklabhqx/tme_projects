import contextlib
import io
import queue
import threading
import unittest
from unittest.mock import MagicMock, patch

import assistant as core
from live_transcribe import RawCapture
import word_transcribe as words
from vosk_stream import Recognizer


class WordTests(unittest.TestCase):
    def test_streaming_frames_no_overlap(self):
        capture = RawCapture(60, .1, streaming=True)
        self.assertEqual(capture.chunk_bytes, 3200)
        self.assertEqual(capture.overlap_bytes, 0)
        self.assertEqual(capture.min_tail_bytes, 2)
        self.assertEqual(capture.items.maxsize, 20)

    def test_streaming_duration_validation(self):
        for seconds, frame in [(0, .1), (601, .1), (60, 0), (60, 2)]:
            with self.assertRaises(ValueError):
                RawCapture(seconds, frame, streaming=True)

    def test_cli_words_has_no_llm_dependency(self):
        with patch.object(core, 'require_server', side_effect=AssertionError('LLM forbidden')), \
             patch.object(words, 'run') as run:
            core.main(['words', '--seconds', '60', '--display'])
        run.assert_called_once_with(60, True)

    def test_foreign_language_rejected_without_capture(self):
        with patch.object(words, 'run') as run, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                core.main(['words', '--language', 'de'])
        run.assert_not_called()

    def test_aligned_pcm_required(self):
        decoder = Recognizer.__new__(Recognizer)
        for pcm in (b'', b'x'):
            with self.assertRaises(ValueError):
                decoder.feed(pcm)

    def test_long_transcript_is_complete_in_terminal_not_lcd_sized(self):
        text = 'the complete terminal transcript must keep every recognized word ' * 4
        text = text.strip()
        capture = MagicMock()
        capture.items = queue.Queue()
        capture.items.put((0, b'\0' * 3200))
        capture.done = threading.Event()
        capture.done.set()
        capture.error = None
        capture.dropped = 0
        decoder = MagicMock()
        decoder.feed.return_value = (True, text)
        decoder.finish.return_value = ''
        output = io.StringIO()
        with patch.object(words, 'RawCapture', return_value=capture) as factory_capture, \
             patch.object(words, 'Recognizer') as factory, \
             patch.object(words, 'StatusDisplay') as ui, \
             patch.object(core, 'check_usb_source'), \
             patch.object(core, 'session_lock', return_value=contextlib.nullcontext()), \
             contextlib.redirect_stdout(output):
            factory.return_value.__enter__.return_value = decoder
            words.run(60, False)
        factory_capture.assert_called_once_with(60, .1, streaming=True)
        self.assertEqual(output.getvalue().strip(), '[final] ' + text)
        final_update = ui.return_value.update.call_args
        self.assertEqual(final_update.args, ('Inactive',))
        rows = final_update.kwargs['caption_lines']
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(len(row) <= 21 for row in rows))
        self.assertEqual(rows[-1].split()[-1], 'word')

    def test_real_partial_events_not_word_animation(self):
        capture = MagicMock()
        capture.items = queue.Queue()
        for _ in range(3):
            capture.items.put((0, b'\0' * 3200))
        capture.done = threading.Event()
        capture.done.set()
        capture.error = None
        capture.dropped = 0
        decoder = MagicMock()
        decoder.feed.side_effect = [(False, 'hello'), (False, 'hello there'), (True, 'hello there')]
        decoder.finish.return_value = ''
        output = io.StringIO()
        with patch.object(words, 'RawCapture', return_value=capture), \
             patch.object(words, 'Recognizer') as factory, \
             patch.object(words, 'StatusDisplay') as ui, \
             patch.object(core, 'check_usb_source'), \
             patch.object(core, 'session_lock', return_value=contextlib.nullcontext()), \
             patch.object(core, 'completion', side_effect=AssertionError('LLM forbidden')), \
             patch.object(core, 'require_server', side_effect=AssertionError('LLM forbidden')), \
             contextlib.redirect_stdout(output):
            factory.return_value.__enter__.return_value = decoder
            words.run(60, False)
        self.assertEqual(output.getvalue().splitlines(),
                         ['[partial] hello', '[partial] hello there', '[final] hello there'])
        self.assertEqual(decoder.feed.call_count, 3)
        capture.close.assert_called_once()
        ui.return_value.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
