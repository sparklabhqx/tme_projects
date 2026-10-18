"""Minimal typed Vosk C API adapter. Offline, persistent CPU streaming decoder."""
import ctypes as C
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class Recognizer:
    def __init__(self):
        folder = ROOT / 'runtime/vosk'
        model_dir = ROOT / 'models/vosk-model-small-en-us-0.15'
        if not (folder / 'libvosk.so').exists() or not model_dir.is_dir():
            raise RuntimeError('Streaming model/runtime missing. Run python3 prepare-streaming.py explicitly.')
        self.model = None
        self.recognizer = None
        self.atomic = C.CDLL(str(folder / 'libatomic.so.1'), mode=C.RTLD_GLOBAL)
        self.lib = C.CDLL(str(folder / 'libvosk.so'))
        signatures = {
            'vosk_set_log_level': ([C.c_int], None),
            'vosk_model_new': ([C.c_char_p], C.c_void_p),
            'vosk_model_free': ([C.c_void_p], None),
            'vosk_recognizer_new': ([C.c_void_p, C.c_float], C.c_void_p),
            'vosk_recognizer_free': ([C.c_void_p], None),
            'vosk_recognizer_reset': ([C.c_void_p], None),
            'vosk_recognizer_accept_waveform': ([C.c_void_p, C.c_char_p, C.c_int], C.c_int),
            'vosk_recognizer_partial_result': ([C.c_void_p], C.c_char_p),
            'vosk_recognizer_result': ([C.c_void_p], C.c_char_p),
            'vosk_recognizer_final_result': ([C.c_void_p], C.c_char_p),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.lib, name)
            function.argtypes, function.restype = args, result
        self.lib.vosk_set_log_level(-1)
        try:
            self.model = self.lib.vosk_model_new(str(model_dir).encode())
            if not self.model:
                raise RuntimeError('Vosk could not load the local English model.')
            self.recognizer = self.lib.vosk_recognizer_new(self.model, 16000.0)
            if not self.recognizer:
                raise RuntimeError('Vosk could not create a streaming recognizer.')
        except BaseException:
            self.close()
            raise

    def feed(self, pcm):
        if not pcm or len(pcm) % 2:
            raise ValueError('Vosk needs aligned nonempty PCM16 mono frames.')
        accepted = self.lib.vosk_recognizer_accept_waveform(self.recognizer, pcm, len(pcm))
        if accepted < 0:
            raise RuntimeError('Local Vosk decoder failed.')
        if accepted:
            result = self.lib.vosk_recognizer_result(self.recognizer)
            return True, json.loads(result).get('text', '')
        result = self.lib.vosk_recognizer_partial_result(self.recognizer)
        return False, json.loads(result).get('partial', '')

    def finish(self):
        return json.loads(self.lib.vosk_recognizer_final_result(self.recognizer)).get('text', '')

    def reset(self):
        self.lib.vosk_recognizer_reset(self.recognizer)

    def close(self):
        if self.recognizer:
            self.lib.vosk_recognizer_free(self.recognizer)
            self.recognizer = None
        if self.model:
            self.lib.vosk_model_free(self.model)
            self.model = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
