"""Continuous local ASR only: uninterrupted raw capture, bounded RAM chunk queue."""
from collections import deque
import os
import queue
import selectors
import signal
import subprocess
import threading
import time
import wave

import assistant as core
from status_display import StatusDisplay

BYTES_PER_SECOND = 32000  # 16000 Hz, mono, signed PCM16 little-endian.
OVERLAP_BYTES = 16000     # 0.5s context to reduce word cuts at chunk boundaries.


def write_wav(path, pcm):
    with wave.open(str(path), 'wb') as out:
        out.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        out.writeframes(pcm[:len(pcm) // 2 * 2])


def without_overlap(previous, text):
    """Drop only an exact >=2-word suffix/prefix repeated across overlapping clips."""
    before, after = previous.split(), text.split()
    for n in range(min(len(before), len(after), 12), 1, -1):
        if [w.casefold().strip('.,!?') for w in before[-n:]] == [w.casefold().strip('.,!?') for w in after[:n]]:
            return ' '.join(after[n:])
    return text


class RawCapture:
    def __init__(self, seconds, chunk_seconds, *, streaming=False):
        valid_chunk = .1 <= chunk_seconds <= 1 if streaming else 4 <= chunk_seconds <= 15
        valid_duration = (seconds is None and streaming) or (
            isinstance(seconds, (int, float)) and 1 <= seconds <= 600)
        if not valid_duration or not valid_chunk:
            raise ValueError('Live capture must be 1–600s (or explicitly continuous streaming); '
                             'streaming frames .1–1s or Whisper chunks 4–15s.')
        self.seconds = seconds
        self.chunk_bytes = int(chunk_seconds * BYTES_PER_SECOND) // 2 * 2
        self.overlap_bytes = 0 if streaming else OVERLAP_BYTES
        self.min_tail_bytes = 2 if streaming else BYTES_PER_SECOND // 2
        self.items = queue.Queue(maxsize=20 if streaming else 2)
        self.stop = threading.Event()
        self.done = threading.Event()
        self.error = None
        self.process = None
        self.dropped = 0
        self.thread = threading.Thread(target=self._record, daemon=True)

    def publish(self, start, pcm):
        try:
            self.items.put_nowait((start, pcm))
        except queue.Full:
            try:
                self.items.get_nowait()
                self.dropped += 1
                core.status('ASR fell behind: dropped one old audio chunk; capture continues')
            except queue.Empty:
                pass
            self.items.put_nowait((start, pcm))  # One producer, so space cannot be stolen.

    def _record(self):
        try:
            self.process = subprocess.Popen(
                ['pw-record', '--target', core.SOURCE, '--rate', '16000', '--channels', '1',
                 '--format', 's16', '-'],  # PipeWire stdout is RAW, not a WAV container.
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                bufsize=0, start_new_session=True)
            deadline = None if self.seconds is None else time.monotonic() + self.seconds
            pending = bytearray()
            overlap = b''
            offset = 0
            os.set_blocking(self.process.stdout.fileno(), False)
            with selectors.DefaultSelector() as poller:
                poller.register(self.process.stdout, selectors.EVENT_READ)
                last_data = time.monotonic()
                while not self.stop.is_set() and (deadline is None or time.monotonic() < deadline):
                    timeout = .2 if deadline is None else min(.2, max(0, deadline - time.monotonic()))
                    if not poller.select(timeout=timeout):
                        if time.monotonic() - last_data > 3:
                            raise RuntimeError('USB microphone stream stalled; check PipeWire routing.')
                        continue
                    try:
                        raw = os.read(self.process.stdout.fileno(), 16384)
                    except BlockingIOError:
                        continue
                    if not raw:
                        raise RuntimeError('USB microphone stream ended unexpectedly.')
                    last_data = time.monotonic()
                    pending.extend(raw)
                    while len(pending) >= self.chunk_bytes:
                        chunk = bytes(pending[:self.chunk_bytes])
                        del pending[:self.chunk_bytes]
                        self.publish((offset - len(overlap)) / BYTES_PER_SECOND, overlap + chunk)
                        offset += len(chunk)
                        overlap = chunk[-self.overlap_bytes:] if self.overlap_bytes else b''
                if len(pending) >= self.min_tail_bytes and not self.stop.is_set():
                    self.publish((offset - len(overlap)) / BYTES_PER_SECOND,
                                 overlap + bytes(pending[:len(pending) // 2 * 2]))
        except Exception as exc:
            self.error = exc
        finally:
            try:
                if self.process is not None:
                    core.stop_child(self.process)
            except Exception as exc:
                self.error = self.error or exc
            self.done.set()

    def close(self):
        self.stop.set()
        self.thread.join(8)
        if self.thread.is_alive():
            if self.process is not None:
                core.signal_group(self.process, signal.SIGKILL)
            raise RuntimeError('Live capture worker did not stop normally.')
        # Remove unprocessed PCM from memory immediately on cancellation.
        while True:
            try:
                self.items.get_nowait()
            except queue.Empty:
                break


def run(seconds=60, chunk_seconds=6, language='en', display=False):
    """No health check, no server dependency, and no completion/LLM path."""
    recorder = RawCapture(seconds, chunk_seconds)
    core.check_usb_source()
    # Verify tmpfs availability before opening the microphone.
    with core.private_audio():
        pass
    with core.session_lock():
        ui = StatusDisplay(display, transcript_only=True)
        recent = deque(maxlen=3)
        previous = ''
        prior_end = None
        started = False
        try:
            ui.update('Listening | transcription only', 'USB mic | no LLM answers')
            core.status(f'LIVE TRANSCRIPTION ONLY — listening for {seconds}s; '
                        f'{chunk_seconds}s chunks, local Whisper; Ctrl-C to stop')
            recorder.thread.start()
            started = True
            while not recorder.done.is_set() or not recorder.items.empty():
                if recorder.error:
                    raise RuntimeError(str(recorder.error))
                try:
                    start, pcm = recorder.items.get(timeout=.2)
                except queue.Empty:
                    continue
                state = 'Finishing | microphone off' if recorder.done.is_set() else 'Listening + transcribing'
                ui.update(state, 'Local Whisper | no LLM answers', ' '.join(recent))
                with core.private_audio() as directory:
                    wav = directory / 'chunk.wav'
                    write_wav(wav, pcm)
                    del pcm
                    try:
                        text, stats = core.transcribe(wav, directory, language)
                    except ValueError as exc:
                        # Quiet/blank chunks are routine, but WAV/JSON errors are not.
                        if not str(exc).startswith(('No usable audio', 'No speech recognized')):
                            raise
                        core.status(f'{start:.1f}s: no speech recognized')
                        previous = ''
                        continue
                if recorder.error:
                    raise RuntimeError(str(recorder.error))
                end = start + stats['audio_seconds']
                # Only deduplicate adjacent overlapping windows, never dropped/gapped audio.
                fresh = without_overlap(previous, text) if prior_end is not None and start < prior_end else text
                previous, prior_end = text, end
                if fresh:
                    print(f'[{start:05.1f}–{end:05.1f}s] {fresh}', flush=True)
                    recent.append(fresh)
                state = 'Finishing | microphone off' if recorder.done.is_set() else 'Listening | transcription only'
                detail = f'Local Whisper | skipped: {recorder.dropped}' if recorder.dropped else 'Local Whisper | no LLM answers'
                ui.update(state, detail, ' '.join(recent))
            if recorder.error:
                raise RuntimeError(str(recorder.error))
            core.status(f'Transcription finished; microphone off; dropped chunks: {recorder.dropped}')
        finally:
            try:
                if started:
                    recorder.close()
            finally:
                ui.update('Stopped | microphone off', 'Transcription only | no LLM', ' '.join(recent))
                ui.close()
