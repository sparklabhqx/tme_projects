import contextlib
import io
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
import wave

import assistant as core
import live_transcribe as live


class LiveTests(unittest.TestCase):
    def test_duration_limits(self):
        for seconds, chunk in [(0, 6), (601, 6), (60, 3), (60, 16)]:
            with self.assertRaises(ValueError):
                live.RawCapture(seconds, chunk)

    def test_queue_bounded_and_drop_reported(self):
        recorder = live.RawCapture(60, 6)
        with patch.object(core, 'status') as status:
            for index in range(3):
                recorder.publish(index * 6, b'audio')
        self.assertEqual(recorder.items.qsize(), 2)
        self.assertEqual(recorder.dropped, 1)
        self.assertEqual(recorder.items.get()[0], 6)
        status.assert_called_once()

    def test_overlap(self):
        self.assertEqual(live.without_overlap('this is my question', 'my question is simple'), 'is simple')
        self.assertEqual(live.without_overlap('yes', 'yes please'), 'yes please')
        self.assertEqual(live.without_overlap('unrelated words', 'new words'), 'new words')

    def test_pcm_wav(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'chunk.wav'
            live.write_wav(path, b'\0' * 32000)
            with wave.open(str(path)) as wav:
                self.assertEqual(wav.getparams()[:4], (1, 2, 16000, 16000))

    def test_cli_live_never_requires_llm(self):
        with patch.object(core, 'require_server', side_effect=AssertionError('LLM forbidden')), \
             patch.object(live, 'run') as run:
            core.main(['live', '--seconds', '12', '--language', 'de'])
        run.assert_called_once_with(12, 6, 'de', False)

    def test_live_only_transcribes_and_cleans_up(self):
        recorder = MagicMock()
        recorder.done = threading.Event()
        recorder.done.set()
        recorder.items = queue.Queue()
        recorder.items.put((0, b'\0' * 32000))
        recorder.error = None
        recorder.dropped = 0

        @contextlib.contextmanager
        def scratch():
            with tempfile.TemporaryDirectory() as d:
                yield Path(d)

        output = io.StringIO()
        with patch.object(live, 'RawCapture', return_value=recorder), \
             patch.object(live, 'StatusDisplay') as ui, \
             patch.object(core, 'check_usb_source'), \
             patch.object(core, 'session_lock', side_effect=scratch), \
             patch.object(core, 'private_audio', side_effect=scratch), \
             patch.object(core, 'transcribe', return_value=('only my words', {'audio_seconds': 1})), \
             patch.object(core, 'completion', side_effect=AssertionError('LLM forbidden')), \
             patch.object(core, 'require_server', side_effect=AssertionError('LLM forbidden')), \
             contextlib.redirect_stdout(output):
            live.run(60, 6, 'en', False)
        self.assertIn('only my words', output.getvalue())
        self.assertNotIn('Assistant:', output.getvalue())
        ui.assert_called_once_with(False, transcript_only=True)
        recorder.close.assert_called_once()
        ui.return_value.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
