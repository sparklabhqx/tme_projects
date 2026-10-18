import contextlib
import io
import os
import subprocess
import unittest
from unittest.mock import patch

import assistant as backend
import terminal_chat as chat


class TTY(io.StringIO):
    def isatty(self):
        return True


class WrappingTests(unittest.TestCase):
    def render(self, text, width=12, chunks=None):
        output = io.StringIO()
        stream = chat.WordStream(output, width=width)
        for chunk in chunks if chunks is not None else [text]:
            stream.feed(chunk)
        stream.finish()
        return output.getvalue()

    def test_words_wrap_not_clipped(self):
        self.assertEqual(self.render('one two three four'), '  one two\n  three four\n')

    def test_streams_before_completion(self):
        output = io.StringIO()
        stream = chat.WordStream(output)
        stream.feed('Hello ')
        self.assertEqual(output.getvalue(), '  Hello')
        stream.feed('world')
        stream.finish()
        self.assertEqual(output.getvalue(), '  Hello world\n')

    def test_chunk_boundaries_do_not_change_output(self):
        text = 'Here is a longwordlongword and a second line.\n\n    indented code();'
        expected = self.render(text)
        for n in range(1, len(text)):
            self.assertEqual(self.render(text, chunks=[text[:n], text[n:]]), expected)
        self.assertEqual(self.render(text, chunks=list(text)), expected)

    def test_long_words_bounded_and_complete(self):
        output = io.StringIO()
        stream = chat.WordStream(output, width=20)
        for _ in range(1000):
            stream.feed('x')
            self.assertLess(len(stream.word), 20)
        stream.finish()
        self.assertEqual(output.getvalue().replace(' ', '').replace('\n', ''), 'x' * 1000)
        self.assertTrue(all(len(line) <= 22 for line in output.getvalue().splitlines()))

    def test_combining_only_stream_has_bounded_storage(self):
        output = io.StringIO()
        stream = chat.WordStream(output, width=20)
        for _ in range(500):
            stream.feed('\u0301')
            self.assertLess(len(stream.word), 80)
        stream.finish()
        self.assertEqual(output.getvalue().count('\u0301'), 500)

    def test_paragraphs_and_code_indentation(self):
        self.assertEqual(self.render('Hi.\n\n```\n    x = 1\n```', width=30),
                         '  Hi.\n\n  ```\n      x = 1\n  ```\n')

    def test_tabs_expand(self):
        self.assertEqual(self.render('\tcode', width=30), '      code\n')

    def test_terminal_cells_unicode(self):
        self.assertEqual(chat.cells('a\u0301界'), 3)
        result = self.render('你好 世界 再见', width=7)
        self.assertEqual(result, '  你好\n  世界\n  再见\n')
        self.assertTrue(all(chat.cells(line) <= 9 for line in result.splitlines()))

    def test_controls_cannot_escape_to_terminal(self):
        result = self.render('hello\x1b[2J\x00\rworld', width=40)
        self.assertNotIn('\x1b', result)
        self.assertNotIn('\x00', result)
        self.assertNotIn('\r', result)

    def test_empty_and_trailing_newline(self):
        self.assertEqual(self.render(''), '')
        self.assertEqual(self.render('hello\n'), '  hello\n')


class TerminalTests(unittest.TestCase):
    def test_piped_output_has_no_ansi(self):
        output = io.StringIO()
        ui = chat.Terminal(output)
        ui.banner()
        ui.begin_answer()
        ui.clear_thinking()
        self.assertNotIn('\x1b', output.getvalue())
        self.assertFalse(ui.color)

    def test_plain_tty_has_no_controls(self):
        output = TTY()
        ui = chat.Terminal(output, plain=True)
        ui.banner()
        ui.begin_answer()
        ui.clear()
        self.assertNotIn('\x1b', output.getvalue())
        self.assertEqual(ui.prompt(), 'You> ')

    def test_dumb_terminal_has_no_controls(self):
        with patch.dict(os.environ, {'TERM': 'dumb'}):
            ui = chat.Terminal(TTY())
            self.assertFalse(ui.controls)
            self.assertFalse(ui.color)

    def test_no_color_respected(self):
        with patch.dict(os.environ, {'NO_COLOR': '', 'TERM': 'xterm-256color'}):
            ui = chat.Terminal(TTY())
            self.assertFalse(ui.color)

    def test_piped_input_never_gets_readline_markers(self):
        with patch.dict(os.environ, {'TERM': 'xterm-256color'}), \
             patch.object(chat.sys, 'stdin', io.StringIO()):
            ui = chat.Terminal(TTY())
            self.assertEqual(ui.prompt(), 'You> ')

    def test_thinking_clears_once(self):
        output = TTY()
        with patch.dict(os.environ, {'TERM': 'xterm-256color'}):
            ui = chat.Terminal(output)
            ui.begin_answer()
            ui.clear_thinking()
            ui.clear_thinking()
        self.assertEqual(output.getvalue().count('\r\x1b[2K'), 1)

    def test_narrow_window_limits_wrapping(self):
        with patch.object(chat.shutil, 'get_terminal_size', return_value=os.terminal_size((30, 20))):
            self.assertEqual(chat.Terminal(io.StringIO(), width=84).stream().width, 26)


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        self.ui = chat.Terminal(self.output, plain=True)
        self.app = chat.Chat(self.ui)
        ready = patch.object(backend, 'require_server')
        ready.start()
        self.addCleanup(ready.stop)

    @staticmethod
    def completion(messages, max_tokens, emit):
        emit('A real ')
        emit('answer.')
        return 'A real answer.', {'finish_reason': 'stop', 'llm_seconds': 1,
                                'first_token_seconds': .5, 'usage': {'completion_tokens': 4}}

    def test_live_client_reused_no_metrics_by_default(self):
        with patch.object(backend, 'completion', side_effect=self.completion) as complete, \
             patch.object(backend, 'capture') as capture, \
             patch.object(backend, 'StatusDisplay') as display:
            self.app.ask('Hello')
        self.assertEqual(complete.call_args.args[0][0]['content'], backend.SYSTEM)
        self.assertEqual(complete.call_args.args[1], 256)
        self.assertIn('A real answer.', self.output.getvalue())
        self.assertNotIn('first token', self.output.getvalue())
        self.assertNotIn('metrics', self.output.getvalue())
        capture.assert_not_called()
        display.assert_not_called()

    def test_context_retained_but_bounded(self):
        with patch.object(backend, 'completion', side_effect=self.completion) as complete:
            for n in range(20):
                self.app.ask(f'Question {n}')
                self.assertLessEqual(len(self.app.history), 8)
        sent = complete.call_args.args[0]
        self.assertEqual(sent[-2]['content'], 'A real answer.')
        self.assertEqual(sent[-1]['content'], 'Question 19')

    def test_history_byte_budget_removes_whole_turns(self):
        self.app.history = [{'role': role, 'content': 'é' * 600}
                            for role in ['user', 'assistant'] * 3]
        with patch.object(backend, 'completion', side_effect=self.completion) as complete:
            self.app.ask('é' * 600)
        self.assertEqual(len(complete.call_args.args[0]), 2)  # System + current user.

    def test_prompt_byte_bound(self):
        with patch.object(backend, 'completion') as complete:
            with self.assertRaisesRegex(ValueError, '2000'):
                self.app.ask('é' * 1001)
            complete.assert_not_called()

    def test_failed_partial_not_committed(self):
        def fail(messages, max_tokens, emit):
            emit('partial word')
            raise RuntimeError('stream broke')
        self.app.history = [{'role': 'user', 'content': 'earlier'},
                            {'role': 'assistant', 'content': 'answer'}]
        before = self.app.history.copy()
        with patch.object(backend, 'completion', side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, 'stream broke'):
                self.app.ask('Hello')
        self.assertEqual(self.app.history, before)
        self.assertIn('partial word', self.output.getvalue())

    def test_cancelled_partial_not_committed(self):
        def cancel(messages, max_tokens, emit):
            emit('unfinished')
            raise KeyboardInterrupt()
        with patch.object(backend, 'completion', side_effect=cancel):
            turns = iter(['Hello', '/quit'])
            self.app.run(lambda _: next(turns))
        self.assertEqual(self.app.history, [])
        self.assertIn('Reply cancelled', self.output.getvalue())

    def test_errors_visible_in_quiet_mode(self):
        with patch.object(backend, 'completion', side_effect=RuntimeError('server offline')):
            turns = iter(['Hello', '/quit'])
            self.app.run(lambda _: next(turns))
        self.assertIn('Error: server offline', self.output.getvalue())

    def test_length_warning_is_not_hidden(self):
        def limited(messages, max_tokens, emit):
            emit('Cut short')
            return 'Cut short', {'finish_reason': 'length'}
        with patch.object(backend, 'completion', side_effect=limited):
            self.app.ask('Hello')
        self.assertIn('Response limit reached', self.output.getvalue())

    def test_debug_metrics_opt_in(self):
        self.app.debug = True
        with patch.object(backend, 'completion', side_effect=self.completion):
            self.app.ask('Hello')
        self.assertIn('first token 0.5s', self.output.getvalue())

    def test_new_clear_help_stats_unknown_and_no_microphone(self):
        self.app.history = [{'role': 'user', 'content': 'forget me'}]
        turns = iter(['/help', '/clear', '/stats', '/new', '/mic 6', '/quit'])
        with patch.object(backend, 'completion') as complete, patch.object(backend, 'capture') as capture:
            self.app.run(lambda _: next(turns))
        self.assertEqual(self.app.history, [])
        self.assertTrue(self.app.debug)
        self.assertIn('Unknown command', self.output.getvalue())
        self.assertNotIn('\x1b', self.output.getvalue())
        complete.assert_not_called()
        capture.assert_not_called()

    def test_eof_and_prompt_interrupt_exit(self):
        for exception in (EOFError, KeyboardInterrupt):
            def end(_):
                raise exception()
            self.app.run(end)

    def test_stop_is_explicit(self):
        turns = iter(['/stop'])
        with patch.object(chat, 'systemctl') as ctl:
            self.app.run(lambda _: next(turns))
        ctl.assert_called_once_with('stop', chat.UNIT)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.ui = chat.Terminal(io.StringIO(), plain=True)

    def test_ready_shared_server_untouched(self):
        with patch.object(backend, 'health', return_value=True), patch.object(chat, 'systemctl') as ctl:
            with chat.model_session(True, self.ui):
                pass
        ctl.assert_not_called()

    def test_no_auto_start_without_flag(self):
        with patch.object(backend, 'health', return_value=False), patch.object(chat, 'systemctl') as ctl:
            with self.assertRaisesRegex(RuntimeError, 'start-server'):
                with chat.model_session(False, self.ui):
                    self.fail('Should not enter')
        ctl.assert_not_called()

    def test_owned_server_stopped_on_exit(self):
        with patch.object(backend, 'health', side_effect=[False, True]), \
             patch.object(chat, 'systemctl', return_value='inactive') as ctl:
            with chat.model_session(True, self.ui):
                pass
        self.assertEqual([call.args[0] for call in ctl.call_args_list], ['show', 'start', 'stop'])

    def test_active_loading_server_is_not_stopped(self):
        for state in ['active', 'activating', 'reloading']:
            with patch.object(backend, 'health', side_effect=[False, True]), \
                 patch.object(chat, 'systemctl', return_value=state) as ctl:
                with chat.model_session(True, self.ui):
                    pass
            self.assertEqual([call.args[0] for call in ctl.call_args_list], ['show', 'start'])

    def test_uncertain_service_state_fails_without_start_or_stop(self):
        for state in ['deactivating', '', 'unknown']:
            with patch.object(backend, 'health', return_value=False), \
                 patch.object(chat, 'systemctl', return_value=state) as ctl:
                with self.assertRaisesRegex(RuntimeError, 'wait/check'):
                    with chat.model_session(True, self.ui):
                        self.fail('Should not enter')
            self.assertEqual(ctl.call_count, 1)

    def test_owned_service_cleanup_on_interrupt_and_disconnect(self):
        for exception in (KeyboardInterrupt, SystemExit):
            with patch.object(backend, 'health', side_effect=[False, True]), \
                 patch.object(chat, 'systemctl', return_value='inactive') as ctl:
                with self.assertRaises(exception):
                    with chat.model_session(True, self.ui):
                        raise exception()
            self.assertEqual(ctl.call_args.args, ('stop', chat.UNIT))

    def test_start_failure_still_attempts_cleanup(self):
        with patch.object(backend, 'health', return_value=False), \
             patch.object(chat, 'systemctl', side_effect=['inactive', RuntimeError('start failed'), '']) as ctl:
            with self.assertRaisesRegex(RuntimeError, 'start failed'):
                with chat.model_session(True, self.ui):
                    self.fail('Should not enter')
        self.assertEqual(ctl.call_args.args, ('stop', chat.UNIT))

    def test_readiness_timeout_is_bounded(self):
        with patch.object(backend, 'health', return_value=False), \
             patch.object(chat, 'systemctl', return_value='inactive') as ctl, \
             patch.object(chat.time, 'monotonic', side_effect=[0, 91]):
            with self.assertRaisesRegex(RuntimeError, '90 seconds'):
                with chat.model_session(True, self.ui):
                    self.fail('Should not enter')
        self.assertEqual(ctl.call_args.args, ('stop', chat.UNIT))

    def test_cleanup_failure_is_visible(self):
        with patch.object(backend, 'health', side_effect=[False, True]), \
             patch.object(chat, 'systemctl', side_effect=['inactive', '', RuntimeError('stop failed')]):
            with chat.model_session(True, self.ui):
                pass
        self.assertIn('Could not stop the model', self.ui.output.getvalue())

    def test_session_lock_precedes_any_service_action(self):
        with patch.object(backend, 'session_lock', side_effect=RuntimeError('already owned')), \
             patch.object(backend, 'health') as health, patch.object(chat, 'systemctl') as ctl, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(chat.main(['--start-server', '--plain']), 1)
        health.assert_not_called()
        ctl.assert_not_called()

    def test_clear_screen_flag_is_still_plain_when_piped(self):
        output = io.StringIO()
        with patch.object(backend, 'session_lock', return_value=contextlib.nullcontext()), \
             patch.object(backend, 'health', return_value=True), \
             patch.object(chat.Chat, 'run'), contextlib.redirect_stdout(output):
            self.assertEqual(chat.main(['--clear-screen']), 0)
        self.assertIn('AI assistant', output.getvalue())
        self.assertNotIn('\x1b', output.getvalue())

    def test_systemctl_errors_do_not_disappear(self):
        error = subprocess.CalledProcessError(1, ['systemctl'], stderr='unit missing\x1b\x00')
        with patch.object(chat.subprocess, 'run', side_effect=error):
            with self.assertRaisesRegex(RuntimeError, 'unit missing') as caught:
                chat.systemctl('start', chat.UNIT)
        self.assertNotIn('\x1b', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
