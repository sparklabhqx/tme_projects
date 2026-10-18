#!/usr/bin/env python3
"""Local-only text and bounded USB-microphone assistant. No cloud fallback."""
import argparse
from array import array
import contextlib
import fcntl
import http.client
import json
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import threading
import sys
import tempfile
import time
import wave

from status_display import StatusDisplay

ROOT = Path(__file__).resolve().parent
HOST, PORT = '127.0.0.1', 8081  # Deliberately not configurable to a remote API.
SOURCE = 'alsa_input.usb-C-Media_Electronics_Inc._USB_PnP_Sound_Device-00.analog-mono'
SYSTEM = ('You are a helpful local assistant on an Arduino VENTUNO Q. '
          'Answer concisely, usually in two or three sentences. '
          'You have no internet access and cannot run commands or control hardware. '
          'Do not claim to have performed actions. Reply in the user\'s language.')


def clean(text):
    """Do not pass model/ASR terminal control sequences through to SSH terminals."""
    return ''.join(c for c in text if c in '\n\t' or (c.isprintable() and c != '\x1b'))


def status(message):
    print(f'[{message}]', file=sys.stderr, flush=True)


def arm_http_deadline(connection, seconds):
    connection.connect()
    sock = connection.sock
    def abort():
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    timer = threading.Timer(seconds, abort)
    timer.daemon = True
    timer.start()
    return timer


def health():
    connection = http.client.HTTPConnection(HOST, PORT, timeout=3)
    timer = None
    try:
        timer = arm_http_deadline(connection, 3)
        connection.request('GET', '/health')
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(4096)).get('status') == 'ok'
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        if timer:
            timer.cancel()
        connection.close()


def require_server():
    if not health():
        raise RuntimeError('Local LLM is not ready. Run ./assistant server start (no cloud fallback).')


def completion(messages, max_tokens=192, emit=None):
    """Streaming loopback request, with no proxy, redirects, tools or remote endpoint."""
    connection = http.client.HTTPConnection(HOST, PORT, timeout=180)
    timer = None
    start = time.monotonic()
    first = None
    output = []
    usage = {}
    server_timings = {}
    finish = None
    done = False
    payload = json.dumps({'model': 'ventuno-local', 'messages': messages,
                          'temperature': 0.3, 'max_tokens': max_tokens,
                          'stream': True, 'stream_options': {'include_usage': True}})
    try:
        timer = arm_http_deadline(connection, 180)
        connection.request('POST', '/v1/chat/completions', body=payload,
                           headers={'Content-Type': 'application/json'})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f'Local LLM HTTP {response.status}: '
                               f'{clean(response.read(2000).decode(errors="replace"))}')
        received = 0
        while True:
            if time.monotonic() - start > 180:
                raise RuntimeError('Local LLM exceeded the 180-second response deadline.')
            raw = response.readline(65537)
            if not raw:
                break
            received += len(raw)
            if len(raw) > 65536 or received > 1024 * 1024:
                raise RuntimeError('Local LLM exceeded the response size limit.')
            if not raw.startswith(b'data:'):
                continue
            data = raw[5:].strip()
            if data == b'[DONE]':
                done = True
                break
            event = json.loads(data)
            if event.get('error'):
                raise RuntimeError(f'Local LLM error: {event["error"]}')
            usage = event.get('usage') or usage
            server_timings = event.get('timings') or server_timings
            for choice in event.get('choices', []):
                finish = choice.get('finish_reason') or finish
                token = clean(choice.get('delta', {}).get('content') or '')
                if token:
                    first = first or time.monotonic()
                    output.append(token)
                    if emit:
                        emit(token)
        if not done:
            raise RuntimeError('Local LLM stream ended unexpectedly; response may be incomplete.')
        answer = ''.join(output).strip()
        if not answer:
            raise RuntimeError('Local LLM returned no text.')
        return answer, {'llm_seconds': round(time.monotonic() - start, 3),
                        'first_token_seconds': round(first - start, 3) if first else None,
                        'usage': usage, 'finish_reason': finish,
                        'generation_tokens_per_second': server_timings.get('predicted_per_second')}
    finally:
        if timer:
            timer.cancel()
        connection.close()


def wav_stats(path):
    with wave.open(str(path), 'rb') as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
            raise ValueError('Audio must be mono PCM16 WAV at 16000 Hz.')
        if wav.getnframes() > 30 * 16000:
            raise ValueError('Audio is limited to 30 seconds per turn.')
        samples = array('h', wav.readframes(wav.getnframes()))
    if sys.byteorder != 'little':
        samples.byteswap()
    if not samples:
        raise ValueError('Audio capture contained no samples.')
    peak = max(abs(x) for x in samples)
    rms = math.sqrt(sum(x*x for x in samples) / len(samples))
    # Short-window energy gate is only a silence guard, NOT a speech detector.
    active = sum(math.sqrt(sum(x*x for x in samples[i:i+320]) /
                          len(samples[i:i+320])) >= 100
                 for i in range(0, len(samples), 320))
    return {'audio_seconds': round(len(samples) / 16000, 3),
            'rms': round(rms, 1), 'peak': peak,
            'clipped_samples': sum(abs(x) >= 32767 for x in samples),
            'active_seconds': round(active * .02, 2)}


def signal_group(process, sig):
    try:
        os.killpg(process.pid, sig)  # Each child starts its own session/group.
    except ProcessLookupError:
        pass


def stop_child(process):
    if getattr(process, '_ventuno_cleaned', False) is True:
        return b'', b''
    for sig, grace in ((signal.SIGINT, 3), (signal.SIGTERM, 1), (signal.SIGKILL, 1)):
        signal_group(process, sig)
        try:
            result = process.communicate(timeout=grace)
            process._ventuno_cleaned = True
            return result
        except subprocess.TimeoutExpired:
            pass
    # Even a descendant with an inherited pipe must not cause an infinite drain.
    for pipe in (process.stdout, process.stderr):
        if pipe:
            pipe.close()
    process.wait(timeout=1)
    process._ventuno_cleaned = True
    raise RuntimeError('Child did not close its output pipes after bounded cancellation.')


def check_usb_source():
    # Fail instead of silently recording some different default input.
    graph = json.loads(subprocess.check_output(['pw-dump'], timeout=5))
    if not any(n.get('info', {}).get('props', {}).get('node.name') == SOURCE for n in graph):
        raise RuntimeError('Configured USB microphone source is missing; run wpctl status -n.')


def capture(path, seconds):
    """Bounded one-shot capture from the named PipeWire USB source."""
    if not 1 <= seconds <= 30:
        raise ValueError('Recording duration must be 1–30 seconds.')
    check_usb_source()
    process = subprocess.Popen(['pw-record', '--target', SOURCE, '--rate', '16000',
                                '--channels', '1', '--format', 's16', str(path)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, start_new_session=True)
    try:
        try:
            _, errors = process.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            _, errors = stop_child(process)
            # PipeWire 1.0.5 pw-record returns 1 after an ordinary SIGINT.
            # Accept it only for our planned stop, without stderr, and with a full WAV below.
            if process.returncode not in (0, 1, 130, -signal.SIGINT) or (process.returncode == 1 and errors.strip()):
                raise RuntimeError(f'Microphone capture failed ({process.returncode}): ' +
                                   clean(errors.decode(errors='replace')))
        else:
            raise RuntimeError('Microphone exited before the recording ended: ' +
                               clean(errors.decode(errors='replace')))
    finally:
        stop_child(process)
    stats = wav_stats(path)
    if stats['audio_seconds'] < max(.5, seconds - .75):
        raise RuntimeError('Microphone capture was shorter than requested; check PipeWire routing.')
    return stats


def transcribe(path, temp_dir, language='en'):
    stats = wav_stats(path)
    if stats['rms'] < 60 or stats['active_seconds'] < .2:
        raise ValueError('No usable audio energy; skipping silence.')
    out = Path(temp_dir) / 'transcript'
    args = [str(ROOT / 'runtime/whisper-cli'), '-m', str(ROOT / 'models/ggml-base.bin'),
            '-f', str(path), '-l', language, '-t', '4', '-ng', '-nt', '-np',
            '-oj', '-of', str(out)]
    start = time.monotonic()
    process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True)
    try:
        stdout, stderr = process.communicate(timeout=180)
        if process.returncode:
            raise RuntimeError('Local ASR failed: ' + clean(stderr.decode(errors='replace')[-1600:]))
    finally:
        stop_child(process)
    result = json.loads(out.with_suffix('.json').read_text())
    text = clean(' '.join(s['text'].strip() for s in result.get('transcription', []))).strip()
    if not text or (text.startswith('[') and text.endswith(']')) or text in ('(silence)', '(blank audio)'):
        raise ValueError('No speech recognized; try again closer to the microphone.')
    return text, {**stats, 'asr_seconds': round(time.monotonic() - start, 3)}


@contextlib.contextmanager
def private_audio():
    # Deliberate tmpfs requirement: no persistent copy or automatic audio upload.
    base = Path('/dev/shm')
    mounts = Path('/proc/self/mountinfo').read_text().splitlines()
    ram_mounted = any(line.split()[4] == str(base.resolve()) and
                      line.split(' - ', 1)[1].split()[0] == 'tmpfs' for line in mounts)
    if not base.is_dir() or not ram_mounted:
        raise RuntimeError('/dev/shm must be a tmpfs RAM mount for temporary audio.')
    with tempfile.TemporaryDirectory(prefix='ventuno-audio-', dir=base) as directory:
        yield Path(directory)


@contextlib.contextmanager
def session_lock():
    # Serializes this UI/microphone frontend, not arbitrary llama API clients.
    lock_dir = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}'))
    with (lock_dir / 'ventuno-assistant.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another assistant session owns the microphone/display. Close it first.') from None
        yield


class Assistant:
    def __init__(self, display=False, max_tokens=192):
        self.ui = StatusDisplay(display)
        self.history = []
        self.max_tokens = max_tokens

    def ask(self, prompt, stats=None):
        prompt = clean(prompt).strip()
        if not prompt:
            raise ValueError('Empty prompt.')
        if len(prompt.encode('utf-8')) > 2000:
            raise ValueError('Prompt too long for this small prototype (max 2000 UTF-8 bytes).')
        require_server()
        status('Thinking | local CPU')
        self.ui.update('Thinking | local CPU', prompt)
        # Small bounded history. Conservative UTF-8-byte budget also bounds tokens.
        history = self.history[-6:]
        while history and sum(len(m['content'].encode('utf-8')) for m in history) + len(prompt.encode('utf-8')) > 2500:
            history = history[2:]
        messages = [{'role': 'system', 'content': SYSTEM}, *history,
                    {'role': 'user', 'content': prompt}]
        print('Assistant: ', end='', flush=True)
        answer, timing = completion(messages, self.max_tokens,
                                    emit=lambda s: print(s, end='', flush=True))
        print(flush=True)
        self.history = [*history, {'role': 'user', 'content': prompt},
                        {'role': 'assistant', 'content': answer}]
        self.ui.update('Response | local CPU', prompt, answer)
        if timing['finish_reason'] == 'length':
            status('Response reached token limit; ask to continue')
        status('metrics ' + json.dumps({**(stats or {}), **timing}))
        return answer, timing

    def audio(self, seconds=6, language='en', audio_file=None, confirm=False):
        require_server()  # Don't record a user who cannot get a response.
        total_start = time.monotonic()
        with private_audio() as directory:
            path = directory / 'capture.wav' if audio_file is None else audio_file
            if audio_file is None:
                status(f'Listening for {seconds}s — speak now (USB microphone)')
                self.ui.update(f'Listening {seconds}s | USB mic')
                stats = capture(path, seconds)
                status('Capture complete: ' + json.dumps(stats))
            status('Transcribing | local Whisper CPU')
            self.ui.update('Transcribing | local Whisper')
            text, stats = transcribe(path, directory, language)
        # RAM recording and intermediate transcript deleted before LLM inference.
        print('Recognized: ' + text, flush=True)
        self.ui.update('Recognized', text)
        if confirm and input('Send this transcription? [y/N] ').strip().lower() != 'y':
            self.ui.update('Cancelled | audio deleted', text)
            status('Not sent to LLM')
            return
        self.ask(text, stats)
        status(f'Audio-to-answer total: {time.monotonic() - total_start:.2f}s')

    def chat(self, language):
        status('Local chat. /mic [1–30 seconds], /language en|de|auto, /new, /quit')
        self.ui.update('Ready | type or /mic')
        while True:
            try:
                prompt = input('You> ').strip()
                if prompt in ('/quit', '/exit'):
                    return
                if prompt == '/new':
                    self.history.clear()
                    self.ui.update('New conversation')
                elif prompt.startswith('/language '):
                    language = prompt.split(maxsplit=1)[1]
                    status('ASR language: ' + language)
                elif prompt == '/mic' or prompt.startswith('/mic '):
                    parts = prompt.split()
                    self.audio(int(parts[1]) if len(parts) > 1 else 6, language)
                elif prompt:
                    self.ask(prompt)
            except EOFError:
                return
            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException) as exc:
                status('Error: ' + clean(str(exc)))
                self.ui.update('Error | see terminal')


def server(action):
    unit = 'ventuno-llm.service'
    if action == 'start':
        subprocess.run(['systemctl', '--user', 'start', unit], check=True)
        for _ in range(90):
            if health():
                status(f'Local LLM ready on {HOST}:{PORT}; CPU only')
                return
            time.sleep(1)
        raise RuntimeError('Server did not become ready. journalctl --user -u ventuno-llm -n 50')
    if action == 'stop':
        subprocess.run(['systemctl', '--user', 'stop', unit], check=True)
        status('Local LLM stopped; no microphone service exists')
    else:
        subprocess.run(['systemctl', '--user', '--no-pager', 'status', unit], check=False)
        status('HTTP health: ' + ('ready' if health() else 'not ready'))


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    service = subs.add_parser('server')
    service.add_argument('action', choices=['start', 'stop', 'status'])
    live = subs.add_parser('live', help='Continuous microphone transcription ONLY; no LLM calls')
    live.add_argument('--seconds', type=int, default=60, choices=range(1, 601), metavar='1..600')
    live.add_argument('--chunk-seconds', type=int, default=6, choices=range(4, 16), metavar='4..15')
    live.add_argument('--language', default='en')
    live.add_argument('--display', action='store_true')
    words = subs.add_parser('words', help='True streaming English partial captions; local Vosk, no LLM')
    word_duration = words.add_mutually_exclusive_group()
    word_duration.add_argument('--seconds', type=int, default=60, choices=range(1, 601), metavar='1..600')
    word_duration.add_argument('--continuous', action='store_true',
                               help='Explicitly keep the microphone on until stopped (for caption autostart)')
    words.add_argument('--language', choices=['en'], default='en', help='Installed streaming model is English only')
    words.add_argument('--display', action='store_true')
    for name in ['ask', 'mic', 'file', 'chat']:
        p = subs.add_parser(name)
        p.add_argument('--display', action='store_true', help='Explicitly drive mounted LCD using existing safety-checked driver')
        p.add_argument('--max-tokens', type=int, default=192, choices=range(1, 513), metavar='1..512')
        if name == 'ask':
            p.add_argument('prompt')
        if name in ('mic', 'file', 'chat'):
            p.add_argument('--language', default='en', help='Whisper code: en, de, auto, ... (default en)')
        if name == 'mic':
            p.add_argument('--seconds', type=int, choices=range(1, 31), default=6, metavar='1..30')
        if name in ('mic', 'file'):
            p.add_argument('--confirm', action='store_true', help='Review transcription before sending it to local LLM')
        if name == 'file':
            p.add_argument('path', type=Path, help='Existing mono PCM16 16kHz WAV, at most 30s; original is retained')
    args = parser.parse_args(argv)
    if args.command == 'server':
        server(args.action)
        return
    if args.command == 'live':
        from live_transcribe import run
        run(args.seconds, args.chunk_seconds, args.language, args.display)
        return
    if args.command == 'words':
        from word_transcribe import run
        run(None if args.continuous else args.seconds, args.display)
        return
    require_server()
    with session_lock():
        app = Assistant(args.display, args.max_tokens)
        try:
            if args.command == 'ask':
                app.ask(args.prompt)
            elif args.command == 'mic':
                app.audio(args.seconds, args.language, confirm=args.confirm)
            elif args.command == 'file':
                app.audio(language=args.language, audio_file=args.path.resolve(), confirm=args.confirm)
            else:
                app.chat(args.language)
        except KeyboardInterrupt:
            app.ui.update('Stopped | microphone off')
            raise
        except Exception:
            app.ui.update('Error | see terminal')
            raise
        finally:
            app.ui.close()


if __name__ == '__main__':
    def shutdown(signum, frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGHUP, shutdown)
    try:
        main()
    except KeyboardInterrupt:
        status('Stopped; recording child closed and temporary audio removed')
        sys.exit(130)
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        status('Error: ' + clean(str(exc)))
        sys.exit(1)
