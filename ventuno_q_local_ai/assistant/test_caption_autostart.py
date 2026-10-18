import contextlib
import io
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

import assistant as core
import live_transcribe as live
import status_display as display
import word_transcribe as words

ROOT = Path(__file__).resolve().parent


class ContinuousCaptureTests(unittest.TestCase):
    def test_continuous_is_explicit_streaming_only(self):
        cap = live.RawCapture(None, .1, streaming=True)
        self.assertIsNone(cap.seconds)
        self.assertEqual(cap.chunk_bytes, 3200)
        self.assertEqual(cap.items.maxsize, 20)
        self.assertEqual(cap.overlap_bytes, 0)
        with self.assertRaises(ValueError):
            live.RawCapture(None, 6)
        for seconds in (0, -1, 601, 'forever'):
            with self.assertRaises(ValueError):
                live.RawCapture(seconds, .1, streaming=True)

    def test_continuous_queue_stays_bounded(self):
        cap = live.RawCapture(None, .1, streaming=True)
        with patch.object(core, 'status'):
            for n in range(100):
                cap.publish(n / 10, b'\0' * 3200)
        self.assertEqual(cap.items.qsize(), 20)
        self.assertEqual(cap.dropped, 80)

    def record_with_fakes(self, cap, clock, read=None, ready=True):
        process = MagicMock()
        process.stdout.fileno.return_value = 42
        selector = MagicMock()
        selector.select.return_value = [object()] if ready else []
        with patch.object(live.subprocess, 'Popen', return_value=process) as popen, \
             patch.object(live.os, 'set_blocking'), \
             patch.object(live.os, 'read', side_effect=read) as read_pcm, \
             patch.object(live.selectors, 'DefaultSelector') as factory, \
             patch.object(live.time, 'monotonic', side_effect=clock), \
             patch.object(core, 'stop_child') as stop:
            factory.return_value.__enter__.return_value = selector
            cap._record()
        stop.assert_called_once_with(process)
        self.assertTrue(cap.done.is_set())
        return read_pcm, selector, popen

    def test_continuous_exceeds_old_600s_limit_then_stops(self):
        cap = live.RawCapture(None, .1, streaming=True)
        count = [0]
        def read(*_):
            count[0] += 1
            if count[0] == 2:
                cap.stop.set()
            return b'\0' * 3200
        _, selector, popen = self.record_with_fakes(cap, [0, 700, 1400], read)
        self.assertIsNone(cap.error)
        self.assertEqual(cap.items.qsize(), 2)
        self.assertEqual(selector.select.call_count, 2)
        self.assertTrue(all(call.kwargs['timeout'] == .2 for call in selector.select.call_args_list))
        args = popen.call_args.args[0]
        self.assertIn(core.SOURCE, args)
        self.assertEqual(args[-1], '-')  # RAM/stdout PCM, not an audio file.

    def test_bounded_capture_still_expires(self):
        cap = live.RawCapture(1, .1, streaming=True)
        read, selector, _ = self.record_with_fakes(cap, [0, 0, 2])
        read.assert_not_called()
        selector.select.assert_not_called()
        self.assertIsNone(cap.error)

    def test_continuous_stall_closes_child_and_reports_error(self):
        cap = live.RawCapture(None, .1, streaming=True)
        self.record_with_fakes(cap, [0, 4], ready=False)
        self.assertIn('stalled', str(cap.error))

    def test_continuous_eof_is_failure_not_silent_success(self):
        cap = live.RawCapture(None, .1, streaming=True)
        self.record_with_fakes(cap, [0], read=lambda *_: b'')
        self.assertIn('ended unexpectedly', str(cap.error))

    def test_continuous_close_drops_queued_audio(self):
        cap = live.RawCapture(None, .1, streaming=True)
        cap.thread = MagicMock()
        cap.thread.is_alive.return_value = False
        cap.publish(0, b'pcm')
        cap.close()
        self.assertTrue(cap.stop.is_set())
        self.assertTrue(cap.items.empty())


class ContinuousWordTests(unittest.TestCase):
    def test_cli_default_remains_bounded(self):
        with patch.object(words, 'run') as run:
            core.main(['words'])
        run.assert_called_once_with(60, False)

    def test_cli_continuous_has_no_llm_dependency(self):
        with patch.object(words, 'run') as run, \
             patch.object(core, 'require_server', side_effect=AssertionError('No LLM')):
            core.main(['words', '--continuous', '--display'])
        run.assert_called_once_with(None, True)

    def test_cli_cannot_combine_duration_and_continuous(self):
        with patch.object(words, 'run') as run, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                core.main(['words', '--continuous', '--seconds', '10'])
        run.assert_not_called()

    def run_words(self, seconds, use_display, alive, done):
        cap = MagicMock()
        cap.done = threading.Event()
        if done:
            cap.done.set()
        cap.items = queue.Queue()
        cap.error = None
        cap.dropped = 0
        ui = MagicMock()
        ui.require_alive.side_effect = alive
        decoder = MagicMock()
        decoder.finish.return_value = ''
        with patch.object(words, 'RawCapture', return_value=cap), \
             patch.object(words, 'StatusDisplay', return_value=ui), \
             patch.object(words, 'Recognizer') as factory, \
             patch.object(core, 'check_usb_source'), \
             patch.object(core, 'session_lock', return_value=contextlib.nullcontext()), \
             patch.object(core, 'status'), \
             patch.object(core, 'completion', side_effect=AssertionError('No LLM')):
            factory.return_value.__enter__.return_value = decoder
            error = None
            try:
                words.run(seconds, use_display)
            except RuntimeError as exc:
                error = exc
        return cap, ui, error

    def test_dead_display_before_capture_fails_closed(self):
        cap, ui, error = self.run_words(None, True, [RuntimeError('LCD stopped')], False)
        self.assertIsNotNone(error)
        cap.thread.start.assert_not_called()
        cap.close.assert_not_called()
        ui.close.assert_called_once()

    def test_dead_display_during_continuous_capture_closes_microphone(self):
        cap, ui, error = self.run_words(None, True, [None, RuntimeError('LCD stopped')], False)
        self.assertIsNotNone(error)
        cap.thread.start.assert_called_once()
        cap.close.assert_called_once()
        self.assertEqual(ui.update.call_args.args, ('Inactive',))
        ui.close.assert_called_once()

    def test_bounded_display_fallback_is_unchanged(self):
        cap, ui, error = self.run_words(60, True, AssertionError('Must not require LCD'), True)
        self.assertIsNone(error)
        ui.require_alive.assert_not_called()
        cap.close.assert_called_once()

    def test_terminal_only_continuous_does_not_require_lcd(self):
        cap, ui, error = self.run_words(None, False, AssertionError('No LCD requested'), True)
        self.assertIsNone(error)
        ui.require_alive.assert_not_called()
        cap.close.assert_called_once()

    def test_required_worker_state(self):
        ui = display.StatusDisplay(False)
        with self.assertRaisesRegex(RuntimeError, 'stopping microphone'):
            ui.require_alive()
        ui.process = MagicMock()
        ui.process.is_alive.return_value = True
        ui.require_alive()
        ui.process.is_alive.return_value = False
        with self.assertRaises(RuntimeError):
            ui.require_alive()

    def test_recognized_text_is_only_stdout(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            words.emit('synthetic privacy probe', False)
            words.emit('synthetic privacy probe', True)
        self.assertIn('synthetic privacy probe', out.getvalue())
        self.assertEqual(err.getvalue(), '')


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.unit = (ROOT / 'ventuno-captions.service').read_text()

    def values(self, key):
        return [line.split('=', 1)[1] for line in self.unit.splitlines()
                if line.startswith(key + '=')]

    def test_boot_dependencies_and_restart(self):
        self.assertEqual(self.values('WantedBy'), ['default.target'])
        self.assertEqual(self.values('After'), ['pipewire.service wireplumber.service'])
        self.assertEqual(self.values('Restart'), ['on-failure'])
        self.assertEqual(self.values('RestartSec'), ['15s'])
        self.assertEqual(self.values('StartLimitIntervalSec'), ['0'])
        self.assertNotIn('ventuno-llm.service', self.unit)

    def test_preflights_are_read_only(self):
        before = self.values('ExecStartPre')
        self.assertEqual(len(before), 3)
        self.assertTrue(before[0].endswith('display.py check'))
        self.assertIn('check_usb_source()', before[1])
        self.assertIn('preview(', before[2])
        self.assertNotIn('--drive', '\n'.join(before))

    def test_single_continuous_capture_not_timed_relaunch(self):
        self.assertEqual(len(self.values('ExecStart')), 1)
        self.assertTrue(self.values('ExecStart')[0].endswith('words --continuous --display'))
        self.assertNotIn('RuntimeMaxSec=', self.unit)
        self.assertNotIn('--seconds', self.unit)

    def test_transcripts_not_logged_and_cleanup_order_preserved(self):
        self.assertEqual(self.values('StandardOutput'), ['null'])
        self.assertEqual(self.values('StandardError'), ['journal'])
        self.assertEqual(self.values('KillMode'), ['mixed'])
        self.assertEqual(self.values('TimeoutStopSec'), ['55s'])
        self.assertEqual(self.values('UMask'), ['0077'])
        self.assertEqual(self.values('LimitCORE'), ['0'])
        self.assertEqual(self.values('NoNewPrivileges'), ['yes'])
        self.assertEqual(self.values('MemoryMax'), ['768M'])

    def management(self, command, *, linger='yes', bluetooth='masked'):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, tools = root / 'home', root / 'bin'
            home.mkdir()
            tools.mkdir()
            log = root / 'commands.log'
            (tools / 'loginctl').write_text('#!/bin/sh\nprintf "%s\\n" "$FAKE_LINGER"\n')
            (tools / 'systemctl').write_text(
                '#!/bin/sh\nprintf "%s\\n" "$*" >> "$COMMAND_LOG"\n'
                'if [ "$1" = "is-enabled" ]; then printf "%s\\n" "$FAKE_BLUETOOTH"; fi\n')
            for path in tools.iterdir():
                path.chmod(0o755)
            env = {**os.environ, 'HOME': str(home), 'PATH': str(tools) + ':' + os.environ['PATH'],
                   'COMMAND_LOG': str(log), 'FAKE_LINGER': linger, 'FAKE_BLUETOOTH': bluetooth}
            result = subprocess.run(['bash', str(ROOT / 'caption-autostart.sh'), command],
                                    env=env, text=True, capture_output=True)
            installed = home / '.config/systemd/user/ventuno-captions.service'
            content = installed.read_text() if installed.exists() else None
            calls = log.read_text().splitlines() if log.exists() else []
            return result, content, calls

    def test_enable_is_explicit_and_installs_matching_unit(self):
        result, installed, calls = self.management('enable')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(installed, self.unit)
        self.assertIn('--user daemon-reload', calls)
        self.assertIn('--user enable --now ventuno-captions.service', calls)
        self.assertIn('microphone stays on', result.stdout)

    def test_enable_refuses_missing_linger(self):
        result, installed, calls = self.management('enable', linger='no')
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(installed)
        self.assertEqual(calls, [])

    def test_enable_refuses_unmasked_bluetooth(self):
        result, installed, calls = self.management('enable', bluetooth='enabled')
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(installed)
        self.assertFalse(any('--user' in call for call in calls))

    def test_disable_also_stops_capture(self):
        result, _, calls = self.management('disable')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(calls, ['--user disable --now ventuno-captions.service'])

    def test_stop_does_not_disable_boot_opt_in(self):
        result, _, calls = self.management('stop')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(calls, ['--user stop ventuno-captions.service'])

    def test_unknown_command_does_not_touch_services(self):
        result, _, calls = self.management('unexpected')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
