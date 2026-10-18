import contextlib
import io
import json
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import wave

import assistant as a
import status_display as ui


class CoreTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(a, 'signal_group')
        self.group_signal = patcher.start()
        self.addCleanup(patcher.stop)

    def make_wav(self, directory, value=0, seconds=1, rate=16000):
        path = Path(directory) / 'sample.wav'
        with wave.open(str(path), 'wb') as wav:
            wav.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
            wav.writeframes(int(value).to_bytes(2, 'little', signed=True) * int(rate * seconds))
        return path

    def test_clean_terminal_controls(self):
        self.assertEqual(a.clean('a\x1b\x00b\r\n'), 'ab\n')

    def test_silence_no_asr(self):
        with tempfile.TemporaryDirectory() as d, patch.object(a.subprocess, 'Popen') as proc:
            with self.assertRaisesRegex(ValueError, 'No usable audio'):
                a.transcribe(self.make_wav(d), d)
            proc.assert_not_called()

    def test_stats(self):
        with tempfile.TemporaryDirectory() as d:
            result = a.wav_stats(self.make_wav(d, value=1000))
        self.assertEqual(result['rms'], 1000)
        self.assertEqual(result['active_seconds'], 1)
        self.assertEqual(result['clipped_samples'], 0)

    def test_reject_wrong_rate(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, '16000'):
                a.wav_stats(self.make_wav(d, rate=48000))

    def test_reject_long_audio(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, '30 seconds'):
                a.wav_stats(self.make_wav(d, seconds=31))

    def test_invalid_capture_duration(self):
        for n in [0, 31, -1]:
            with self.assertRaises(ValueError):
                a.capture(Path('/not-used'), n)

    @patch.object(a.subprocess, 'check_output', return_value=b'[]')
    @patch.object(a.subprocess, 'Popen')
    def test_missing_named_mic(self, proc, graph):
        with self.assertRaisesRegex(RuntimeError, 'source is missing'):
            a.capture(Path('/not-used'), 1)
        proc.assert_not_called()

    def test_capture_stops_and_finalizes(self):
        proc = MagicMock()
        proc.communicate.side_effect = [subprocess.TimeoutExpired('pw-record', 1), (b'', b'')]
        proc.returncode = 1  # Observed normal pw-record SIGINT exit on PipeWire 1.0.5.
        proc.poll.return_value = 1
        graph = json.dumps([{'info': {'props': {'node.name': a.SOURCE}}}]).encode()
        with patch.object(a.subprocess, 'check_output', return_value=graph), \
             patch.object(a.subprocess, 'Popen', return_value=proc) as popen, \
             patch.object(a, 'wav_stats', return_value={'audio_seconds': 1}):
            self.assertEqual(a.capture(Path('/not-used'), 1), {'audio_seconds': 1})
        self.group_signal.assert_called_once_with(proc, signal.SIGINT)
        self.assertIn(a.SOURCE, popen.call_args.args[0])
        self.assertTrue(popen.call_args.kwargs['start_new_session'])

    def test_capture_early_exit_is_error(self):
        proc = MagicMock(returncode=0)
        proc.communicate.return_value = (b'', b'gone')
        proc.poll.return_value = 0
        graph = json.dumps([{'info': {'props': {'node.name': a.SOURCE}}}]).encode()
        with patch.object(a.subprocess, 'check_output', return_value=graph), \
             patch.object(a.subprocess, 'Popen', return_value=proc):
            with self.assertRaisesRegex(RuntimeError, 'before the recording ended'):
                a.capture(Path('/not-used'), 1)

    def test_child_cleanup_escalates(self):
        proc = MagicMock()
        proc.poll.return_value = None
        proc.communicate.side_effect = [subprocess.TimeoutExpired('x', 1),
                                       subprocess.TimeoutExpired('x', 1), (b'', b'')]
        a.stop_child(proc)
        self.assertEqual([call.args[1] for call in self.group_signal.call_args_list],
                         [signal.SIGINT, signal.SIGTERM, signal.SIGKILL])

    @unittest.skipUnless(Path('/dev/shm').is_dir(), 'Linux tmpfs')
    def test_ram_audio_cleanup_on_exception(self):
        directory = None
        with self.assertRaises(ValueError):
            with a.private_audio() as directory:
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
                (directory / 'audio.wav').write_bytes(b'private')
                raise ValueError('cancelled')
        self.assertFalse(directory.exists())

    def stream(self, chunks):
        response = MagicMock(status=200)
        response.readline.side_effect = list(chunks) + [b'']
        connection = MagicMock()
        connection.getresponse.return_value = response
        return connection

    def test_stream_loopback_and_metrics(self):
        events = [b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n',
                  b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"completion_tokens":1}}\n',
                  b'data: [DONE]\n']
        connection = self.stream(events)
        with patch.object(a.http.client, 'HTTPConnection', return_value=connection) as factory:
            text, metrics = a.completion([{'role': 'user', 'content': 'Hi'}])
        factory.assert_called_once_with('127.0.0.1', 8081, timeout=180)
        connection.close.assert_called_once()
        self.assertEqual(text, 'Hello')
        self.assertEqual(metrics['usage']['completion_tokens'], 1)
        self.assertEqual(metrics['finish_reason'], 'stop')

    def test_no_space_sse_data(self):
        connection = self.stream([b'data:{"choices":[{"delta":{"content":"OK"}}]}\n',
                                  b'data:[DONE]\n'])
        with patch.object(a.http.client, 'HTTPConnection', return_value=connection):
            self.assertEqual(a.completion([])[0], 'OK')

    def test_oversized_stream_is_error(self):
        connection = self.stream([b'data:' + b'x' * 65536])
        with patch.object(a.http.client, 'HTTPConnection', return_value=connection):
            with self.assertRaisesRegex(RuntimeError, 'size limit'):
                a.completion([])

    def test_truncated_stream_is_error(self):
        connection = self.stream([b'data: {"choices":[]}\n'])
        with patch.object(a.http.client, 'HTTPConnection', return_value=connection):
            with self.assertRaisesRegex(RuntimeError, 'ended unexpectedly'):
                a.completion([])
        connection.close.assert_called_once()

    def test_redirect_is_not_followed(self):
        connection = self.stream([])
        connection.getresponse.return_value.status = 302
        connection.getresponse.return_value.read.return_value = b'external'
        with patch.object(a.http.client, 'HTTPConnection', return_value=connection):
            with self.assertRaisesRegex(RuntimeError, 'HTTP 302'):
                a.completion([])
        self.assertEqual(connection.request.call_count, 1)

    def test_offline_health_failure(self):
        with patch.object(a.http.client, 'HTTPConnection') as factory:
            factory.return_value.request.side_effect = OSError('refused')
            self.assertFalse(a.health())

    def test_audio_requires_server_before_capture(self):
        with patch.object(a, 'require_server', side_effect=RuntimeError('offline')), \
             patch.object(a, 'capture') as capture:
            app = a.Assistant()
            with self.assertRaises(RuntimeError):
                app.audio()
            capture.assert_not_called()

    def test_prompt_bound(self):
        app = a.Assistant()
        with self.assertRaises(ValueError):
            app.ask('x' * 2001)

    def test_no_display_no_process(self):
        with patch.object(ui.mp, 'get_context') as ctx:
            display = ui.StatusDisplay(False)
            display.update('test')
            display.close()
            ctx.assert_not_called()

    def test_ui_wrapping_and_bounds(self):
        from PIL import ImageFont
        font = ImageFont.load_default()
        result = ui.lines('x' * 1000, font, 100, 2)
        self.assertEqual(len(result), 2)
        self.assertTrue(result[-1].endswith('...'))
        for y, tile in ui.render_rows(('Listening', 'What is a microcontroller?', 'A tiny computer.')):
            self.assertLessEqual(20 + tile.width, 480)
            self.assertLessEqual(y + tile.height, 320)

    def test_asr_parses_local_json(self):
        with tempfile.TemporaryDirectory() as d:
            audio = self.make_wav(d, value=1000)
            (Path(d) / 'transcript.json').write_text(json.dumps({'transcription': [{'text': ' Hello local world.'}]}))
            proc = MagicMock(returncode=0)
            proc.communicate.return_value = (b'', b'')
            proc.poll.return_value = 0
            with patch.object(a.subprocess, 'Popen', return_value=proc) as popen:
                text, stats = a.transcribe(audio, d, 'de')
            self.assertEqual(text, 'Hello local world.')
            self.assertIn('-ng', popen.call_args.args[0])
            self.assertIn('de', popen.call_args.args[0])

    def test_capture_interrupt_cleans_child(self):
        proc = MagicMock()
        proc.communicate.side_effect = [KeyboardInterrupt(), (b'', b'')]
        proc.poll.return_value = None
        graph = json.dumps([{'info': {'props': {'node.name': a.SOURCE}}}]).encode()
        with patch.object(a.subprocess, 'check_output', return_value=graph), \
             patch.object(a.subprocess, 'Popen', return_value=proc):
            with self.assertRaises(KeyboardInterrupt):
                a.capture(Path('/not-used'), 1)
        self.group_signal.assert_called_once_with(proc, signal.SIGINT)

    def test_fake_display_worker_and_final_snapshot(self):
        # Exercise real spawn/IPC/shutdown with a slow fake driver, no GPIO.
        with tempfile.TemporaryDirectory() as d:
            driver = Path(d) / 'display.py'
            driver.write_text('''from contextlib import contextmanager
from pathlib import Path
import time
class LCD:
    def show(self, image, x=0, y=0):
        time.sleep(.05)
        with Path(__file__).with_suffix('.log').open('a') as f:
            f.write(f'{x},{y},{image.size}\\n')
@contextmanager
def connected_display():
    try:
        yield LCD()
    finally:
        Path(__file__).with_suffix('.closed').touch()
''')
            display = ui.StatusDisplay(True, Path(d))
            start = a.time.monotonic()
            for n in range(100):
                display.update('Response', str(n), 'local answer')
            self.assertLess(a.time.monotonic() - start, .5)
            self.assertEqual(json.loads(display.updates.value)[1], '99')
            display.close()
            self.assertTrue(driver.with_suffix('.closed').exists())
            transfers = driver.with_suffix('.log').read_text().splitlines()
            self.assertGreaterEqual(len(transfers), 1)
            self.assertEqual(transfers.count('0,0,(480, 320)'), 1)

    def test_ui_latest_snapshot_is_bounded(self):
        import multiprocessing as mp
        display = ui.StatusDisplay(False)
        display.process = MagicMock()
        display.process.is_alive.return_value = True
        display.updates = mp.get_context('spawn').Array('c', 32768)
        for n in range(100):
            display.update(str(n), 'question', 'answer')
        self.assertEqual(json.loads(display.updates.value)[0], '99')


if __name__ == '__main__':
    unittest.main()
