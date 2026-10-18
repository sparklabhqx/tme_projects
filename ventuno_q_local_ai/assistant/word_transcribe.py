"""True local partial captions: persistent Vosk, 100ms PCM frames, no LLM."""
import queue
import sys
import time

import assistant as core
from live_transcribe import RawCapture
from status_display import StatusDisplay
from vosk_stream import Recognizer
from caption_page import CaptionPage


def emit(text, final=False):
    kind = 'final' if final else 'partial'
    if sys.stdout.isatty():
        # Replace a provisional line, rather than pretending early hypotheses are final.
        print('\r\033[K' + f'[{kind}] ' + text, end='\n' if final else '', flush=True)
    else:
        print(f'[{kind}] {text}', flush=True)


def run(seconds=60, display=False):
    recorder = RawCapture(seconds, .1, streaming=True)
    core.check_usb_source()
    with core.session_lock(), Recognizer() as recognizer:
        ui = StatusDisplay(display, transcript_only=True)
        page = CaptionPage()
        partial = ''
        dropped = 0
        started = False
        first_partial = None
        start = time.monotonic()

        def caption(text, final):
            nonlocal partial, first_partial
            text = core.clean(text).strip()
            if not final and text == partial:
                return
            if text:
                if first_partial is None:
                    first_partial = time.monotonic() - start
                    core.status(f'First recognized words after {first_partial:.3f}s of listening')
                emit(text, final)
            partial = '' if final else text
            rows = page.update(text, final)
            ui.update('Inactive' if recorder.done.is_set() else 'Active',
                      caption_lines=rows, caption_deadline=page.deadline)

        try:
            ui.update('Inactive')
            if seconds is None and display:
                ui.require_alive()
            duration = 'continuously until stopped' if seconds is None else f'for {seconds}s'
            core.status(f'LIVE WORDS — listening {duration}; local Vosk CPU, '
                        '100ms frames, provisional captions; no LLM. Ctrl-C to stop.')
            recorder.thread.start()
            started = True
            ui.update('Active')
            while not recorder.done.is_set() or not recorder.items.empty():
                if seconds is None and display:
                    # An unattended display session must not keep recording if its
                    # worker failed. Capture closes before the service can retry.
                    ui.require_alive()
                if recorder.error:
                    raise RuntimeError(str(recorder.error))
                # Runs even on unchanged hypotheses or a temporarily empty queue.
                # Only LCD presentation expires; capture/decoder/terminal stay live.
                if page.expire():
                    ui.update('Inactive' if recorder.done.is_set() else 'Active',
                              caption_lines=page.visible)
                    core.status('Caption cleared after 4s without new transcription')
                try:
                    _, pcm = recorder.items.get(timeout=.1)
                except queue.Empty:
                    continue
                if recorder.dropped != dropped:
                    dropped = recorder.dropped
                    recognizer.reset()
                    partial = ''
                    core.status('Audio frames were skipped; streaming recognizer reset')
                final, text = recognizer.feed(pcm)
                del pcm
                if recorder.error:
                    raise RuntimeError(str(recorder.error))
                caption(text, final)
            if recorder.error:
                raise RuntimeError(str(recorder.error))
            caption(recognizer.finish(), True)
            core.status(f'Word transcription finished; microphone off; skipped frames: {dropped}')
        finally:
            try:
                if started:
                    recorder.close()
            finally:
                page.expire()
                ui.update('Inactive', caption_lines=page.visible,
                          caption_deadline=page.deadline)
                ui.close()
