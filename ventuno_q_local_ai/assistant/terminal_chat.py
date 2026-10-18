#!/usr/bin/env python3
"""Readable, real terminal chat with the existing local-only board LLM.

No microphone, GPIO, cloud, tools, transcript files, or playback. Uses the same
bounded streaming HTTP client as assistant.py. No third-party dependencies.
"""
import argparse
import contextlib
import http.client
import os
import shutil
import signal
import subprocess
import sys
import time
import unicodedata

import assistant as backend

try:
    import readline  # In-memory editing/history only; never load/save a file.
except ImportError:
    readline = None

UNIT = 'ventuno-llm.service'


def cells(text):
    """Terminal-cell estimate for ordinary text, combining marks and CJK."""
    return sum(0 if unicodedata.combining(c) else
               2 if unicodedata.east_asian_width(c) in ('W', 'F') else 1
               for c in text)


class WordStream:
    """Incremental word wrapping; retain at most one display-width word.

    Newlines/indentation/code fences remain text, not rendered Markdown. Only
    whitespace boundaries are used for soft wrapping; long words hard-wrap.
    A word is emitted when its boundary arrives, not with a fake typing timer.
    """
    def __init__(self, output, width=84, indent='  '):
        self.output = output
        self.width = max(2, width)
        self.indent = indent
        self.column = 0
        self.word = ''
        self.spaces = 0
        self.line_start = True

    def _write(self, text):
        self.output.write(text)
        self.output.flush()

    def _newline(self):
        self._write('\n')
        self.column = 0
        self.line_start = True

    def _char(self, char):
        size = cells(char)
        if self.column + size > self.width:
            self._newline()
        if self.line_start:
            self._write(self.indent)
            self.line_start = False
        self._write(char)
        self.column += size

    def _flush_word(self):
        if not self.word:
            return
        if self.column and self.column + self.spaces + cells(self.word) > self.width:
            self._newline()
            self.spaces = 0  # Discard only the inter-word soft-wrap separator.
        for _ in range(self.spaces):
            self._char(' ')
        for char in self.word:
            self._char(char)
        self.word = ''
        self.spaces = 0

    def feed(self, text):
        for char in backend.clean(text):
            if char == '\n':
                self._flush_word()
                self.spaces = 0
                self._newline()
            elif char in ' \t':
                self._flush_word()
                self.spaces += (4 - (self.column + self.spaces) % 4) if char == '\t' else 1
                # Bound indentation too, even for a pathological whitespace stream.
                if self.spaces >= self.width:
                    for _ in range(self.spaces):
                        self._char(' ')
                    self.spaces = 0
            else:
                self.word += char
                if cells(self.word) >= self.width or len(self.word) >= self.width * 4:
                    self._flush_word()

    def finish(self):
        self._flush_word()
        self.spaces = 0
        if not self.line_start:
            self._newline()


class Terminal:
    def __init__(self, output=None, *, plain=False, width=84):
        self.output = output if output is not None else sys.stdout
        self.controls = self.output.isatty() and os.environ.get('TERM') != 'dumb' and not plain
        self.color = self.controls and 'NO_COLOR' not in os.environ
        self.max_width = width
        self.thinking = False

    def write(self, text):
        self.output.write(text)
        self.output.flush()

    def style(self, text, code='1'):
        return f'\x1b[{code}m{text}\x1b[0m' if self.color else text

    def banner(self):
        self.write('\n' + self.style('  VENTUNO Q  /  AI assistant') + '\n')
        self.write('  Local CPU · text only · no cloud\n')
        self.write('  /new  new chat    /help  commands    /quit  exit\n\n')

    def notice(self, text):
        self.write('  ' + backend.clean(str(text)) + '\n\n')

    def prompt(self):
        if self.color and readline is not None and sys.stdin.isatty():
            # Mark invisible ANSI spans for readline's cursor/line-wrap accounting.
            return '\001\x1b[1;36m\002You>\001\x1b[0m\002 '
        return 'You> '

    def begin_answer(self):
        self.write('\n' + self.style('Assistant', '1;36') + '\n')
        if self.controls:
            self.write('  Thinking…')
            self.thinking = True

    def clear_thinking(self):
        if self.thinking:
            self.write('\r\x1b[2K')
            self.thinking = False

    def stream(self):
        columns = shutil.get_terminal_size((88, 24)).columns
        return WordStream(self.output, width=min(self.max_width, max(2, columns - 4)))

    def clear(self):
        if self.controls:
            self.write('\x1b[2J\x1b[H')
        self.banner()


def systemctl(*args):
    try:
        result = subprocess.run(['systemctl', '--user', *args], check=True,
                                capture_output=True, text=True, timeout=20)
    except subprocess.CalledProcessError as exc:
        detail = backend.clean(exc.stderr or str(exc)).strip()
        raise RuntimeError(f'Local model service: {detail}') from None
    return result.stdout.strip()


@contextlib.contextmanager
def model_session(start_server, terminal):
    """Restore initial service state on normal exit/cancellation/SSH disconnect.

    The existing frontend lock is held around this scope. A model already active
    (even if still loading) is never considered ours to stop automatically.
    """
    started_here = False
    try:
        if not backend.health():
            if not start_server:
                raise RuntimeError('Local model is not ready. Use --start-server, or ./assistant server start.')
            state = systemctl('show', UNIT, '-p', 'ActiveState', '--value')
            if state not in ('inactive', 'failed', 'active', 'activating', 'reloading'):
                raise RuntimeError(f'Local model service is {state or "unknown"}; wait/check it before starting a chat.')
            started_here = state in ('inactive', 'failed')
            terminal.notice('Starting the local model…')
            systemctl('start', UNIT)
            deadline = time.monotonic() + 90
            while not backend.health():
                if time.monotonic() >= deadline:
                    raise RuntimeError('Local model did not become ready within 90 seconds.')
                time.sleep(.5)
        if started_here:
            terminal.notice('Ready. The model will stop when you close this chat.')
        else:
            terminal.notice('Ready. Reusing the running model; /quit leaves it running, /stop unloads it.')
        yield
    finally:
        if started_here:
            try:
                systemctl('stop', UNIT)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                terminal.notice(f'Could not stop the model: {exc}. Run ./assistant server stop.')


class Chat:
    def __init__(self, terminal, *, max_tokens=256, debug=False):
        self.terminal = terminal
        self.max_tokens = max_tokens
        self.debug = debug
        self.history = []

    def ask(self, prompt):
        prompt = backend.clean(prompt).strip()
        if not prompt:
            return
        if len(prompt.encode('utf-8')) > 2000:
            raise ValueError('Please keep each message under 2000 UTF-8 bytes.')
        backend.require_server()
        history = self.history[-6:]
        while history and sum(len(m['content'].encode('utf-8')) for m in history) + len(prompt.encode('utf-8')) > 2500:
            history = history[2:]
        messages = [{'role': 'system', 'content': backend.SYSTEM}, *history,
                    {'role': 'user', 'content': prompt}]
        self.terminal.begin_answer()
        stream = self.terminal.stream()

        def emit(token):
            self.terminal.clear_thinking()
            stream.feed(token)

        try:
            answer, timing = backend.completion(messages, self.max_tokens, emit=emit)
        finally:
            self.terminal.clear_thinking()
            stream.finish()
            self.terminal.write('\n')
        # Commit only a fully successful turn, never an interrupted/failed prefix.
        self.history = [*history, {'role': 'user', 'content': prompt},
                        {'role': 'assistant', 'content': answer}]
        if timing.get('finish_reason') == 'length':
            self.terminal.notice('Response limit reached — ask me to continue.')
        if self.debug:
            self.terminal.notice(f"{timing.get('llm_seconds')}s · first token {timing.get('first_token_seconds')}s · {timing.get('usage', {}).get('completion_tokens', '?')} tokens")

    def run(self, read_input=input):
        while True:
            try:
                prompt = read_input(self.terminal.prompt()).strip()
            except (EOFError, KeyboardInterrupt):
                self.terminal.write('\n')
                return
            if not prompt:
                continue
            if prompt in ('/quit', '/exit'):
                return
            if prompt == '/new':
                self.history.clear()
                if readline is not None:
                    readline.clear_history()
                self.terminal.notice('New conversation. Previous context forgotten.')
            elif prompt == '/clear':
                self.terminal.clear()
            elif prompt == '/help':
                self.terminal.notice('/new   Forget conversation context\n'
                                     '  /clear Clear the screen, keep context\n'
                                     '  /stats Show/hide response timings\n'
                                     '  /quit  Exit (stop the model only if this chat started it)\n'
                                     '  /stop  Stop the model and exit, even if already running\n'
                                     '  Ctrl-C during a reply cancels it; at the prompt it exits.\n'
                                     '  Text only — no microphone, hardware control, or saved chat log.')
            elif prompt == '/stats':
                self.debug = not self.debug
                self.terminal.notice('Response timings ' + ('on.' if self.debug else 'off.'))
            elif prompt == '/stop':
                try:
                    systemctl('stop', UNIT)
                except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                    self.terminal.notice(f'Error: {exc}')
                    continue
                self.terminal.notice('Local model stopped.')
                return
            elif prompt.startswith('/'):
                self.terminal.notice('Unknown command. /help lists commands. This chat is text only.')
            else:
                try:
                    self.ask(prompt)
                except KeyboardInterrupt:
                    self.terminal.notice('Reply cancelled. The unfinished turn was not added to context.')
                except (RuntimeError, ValueError, OSError, http.client.HTTPException) as exc:
                    self.terminal.notice(f'Error: {exc}')


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start-server', action='store_true', help='Start the local model if needed; stop it on exit if started here')
    parser.add_argument('--plain', action='store_true', help='No ANSI styling/control sequences')
    parser.add_argument('--clear-screen', action='store_true', help='Start with a fresh visible terminal screen; never clears piped output')
    parser.add_argument('--debug', action='store_true', help='Show a short timing line after answers')
    parser.add_argument('--max-tokens', type=int, choices=range(1, 513), default=256, metavar='1..512')
    parser.add_argument('--width', type=int, choices=range(20, 121), default=84, metavar='20..120')
    args = parser.parse_args(argv)
    terminal = Terminal(plain=args.plain, width=args.width)
    if args.clear_screen:
        terminal.clear()
    else:
        terminal.banner()
    try:
        # Reuse the production lock; never start beside a live caption/mic owner.
        with backend.session_lock(), model_session(args.start_server, terminal):
            Chat(terminal, max_tokens=args.max_tokens, debug=args.debug).run()
        terminal.notice('Goodbye.')
        return 0
    except KeyboardInterrupt:
        terminal.notice('Stopped.')
        return 130
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        terminal.notice(f'Error: {exc}')
        return 1


if __name__ == '__main__':
    def shutdown(signum, _frame):
        # Unlike Ctrl-C during a reply, disconnect/termination must exit completely.
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGHUP, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    sys.exit(main())
