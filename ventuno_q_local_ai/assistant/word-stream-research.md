# Vosk 0.3.45 local streaming ASR on Ubuntu 24.04 ARM64

_Checked 2026-09-24. Research only: no packages/models were installed and the 39.3 MiB model was not downloaded._

## Verdict

**Viable.** The official `vosk-0.3.45-py3-none-manylinux2014_aarch64.whl` contains `vosk/libvosk.so` (7,496,288 bytes; wheel is 2,368,543 bytes). Its `py3-none-manylinux2014_aarch64` tag is Python-ABI-independent, so Python 3.12 can extract the wheel as a ZIP and load the `.so` directly with stdlib `ctypes`; importing/installing Vosk's Python wrapper and its `cffi`, `requests`, `tqdm`, `srt`, and `websockets` dependencies is unnecessary.

Ubuntu 24.04 ARM64 is newer than the wheel's glibc/manylinux2014 baseline. The tagged build statically links Kaldi/OpenBLAS; the library references the normal system runtimes `libc.so.6`, `libm.so.6`, `libstdc++.so.6`, `libgcc_s.so.1`, and `libatomic.so.1` (`libatomic1` on Ubuntu). A target-device `ctypes.CDLL(...)` smoke test/`ldd` check is still prudent, especially on a minimal image; this research did not execute the Linux binary.

Do **not** `import vosk` when avoiding dependencies. Extract the wheel and load the absolute path to `vosk/libvosk.so`.

## Exact C ABI / `ctypes` declarations

The exported names include the `vosk_` prefix (there are no bare `model_new` symbols):

```c
VoskModel *vosk_model_new(const char *model_path);
void vosk_model_free(VoskModel *model);
VoskRecognizer *vosk_recognizer_new(VoskModel *model, float sample_rate);
int vosk_recognizer_accept_waveform(VoskRecognizer *, const char *data, int length);
const char *vosk_recognizer_partial_result(VoskRecognizer *);
const char *vosk_recognizer_result(VoskRecognizer *);
const char *vosk_recognizer_final_result(VoskRecognizer *);
void vosk_recognizer_free(VoskRecognizer *);
```

Safe declarations for Python 3.12:

```python
from ctypes import CDLL, c_char_p, c_float, c_int, c_void_p

v = CDLL("/absolute/path/to/vosk/libvosk.so")
v.vosk_model_new.argtypes = [c_char_p]
v.vosk_model_new.restype = c_void_p
v.vosk_model_free.argtypes = [c_void_p]
v.vosk_model_free.restype = None
v.vosk_recognizer_new.argtypes = [c_void_p, c_float]
v.vosk_recognizer_new.restype = c_void_p
v.vosk_recognizer_accept_waveform.argtypes = [c_void_p, c_char_p, c_int]
v.vosk_recognizer_accept_waveform.restype = c_int
for name in ("vosk_recognizer_partial_result", "vosk_recognizer_result",
             "vosk_recognizer_final_result"):
    fn = getattr(v, name)
    fn.argtypes = [c_void_p]
    fn.restype = c_char_p
v.vosk_recognizer_free.argtypes = [c_void_p]
v.vosk_recognizer_free.restype = None
```

`c_char_p` is suitable for PCM bytes because Vosk uses the explicit byte length, including across embedded NULs. Check model/recognizer handles for NULL. Result pointers contain UTF-8 **JSON**, not Python dictionaries; copy/parse immediately with `json.loads(...)`. Free the recognizer and then the model.

`accept_waveform` expects signed 16-bit mono PCM and byte length. It returns `0` while decoding, `1` when an endpoint/silence is detected (then call `result`), and `-1` on exception. Call `partial_result` after ordinary chunks. `final_result` flushes remaining audio at end-of-stream; it is not the per-word polling API.

## Model directory and vocabulary expectations

Use the official `vosk-model-small-en-us-0.15.zip` and pass `vosk_model_new` the extracted **top-level model directory**, e.g. `/models/vosk-model-small-en-us-0.15`, not the ZIP or its parent.

The archive has the expected v2 layout: `am/final.mdl`, `conf/{model,mfcc}.conf`, `graph/{HCLr,Gr}.fst`, `graph/disambig_tid.int`, `graph/phones/word_boundary.int`, and the `ivector/` files. It intentionally has no separate `graph/words.txt`: Vosk first reads the output symbol table embedded in `Gr.fst`, falling back to `graph/words.txt` only when a graph has no symbols. No external dictionary should be invented or added.

The standard recognizer uses that bundled vocabulary/language model. Out-of-vocabulary names and jargon cannot be emitted accurately; `vosk_model_find_word(model, word)` returns a symbol ID or `-1` and can check availability. This small HCLr/Gr model also supports constrained/dynamic grammar through the separate grammar recognizer API if needed.

## Genuine partials, latency, and accuracy caveats

This is genuine fully local streaming ASR: feed short chunks synchronously and poll `partial_result`. For richer word partials, also declare/call:

```c
void vosk_recognizer_set_partial_words(VoskRecognizer *, int enabled);
void vosk_recognizer_set_words(VoskRecognizer *, int enabled);
```

The first adds a `partial_result` word array with word/start/end/confidence; otherwise partial JSON is chiefly `{"partial":"..."}`. The second adds word details to endpoint/final results.

Important limitations:

- A partial is a mutable hypothesis, **not a committed word stream**. Earlier words—especially the last few—can be revised. A UI can diff successive partial strings, but should mark them provisional until an endpoint result.
- The model's own README reports **0.15 s right-context latency** and 0.11x real time on an unspecified desktop. Actual delay adds capture chunk size, scheduler/FFI time, and enough speech to identify a word. Use roughly 20–100 ms chunks and benchmark on the actual ARM board.
- Final utterance latency is longer than partial latency: this model's endpoint configuration includes 0.5/0.75/1.0 s trailing-silence rules. Do not repeatedly call `final_result` to force individual words.
- Official WER is 9.85% on LibriSpeech test-clean and 10.38% on TEDLIUM. Live microphones, noise, accents, names, and domain language can be materially worse; partial hypotheses are generally less accurate than endpoint results. Output has no native punctuation/casing.
- The model is 16 kHz wideband (`conf/mfcc.conf`). Pass the true sample rate to `recognizer_new`; preferably capture/resample to 16 kHz, mono, PCM16 little-endian. A sample-rate mismatch is an explicit accuracy failure mode.
- Official guidance puts small models near 300 MiB runtime memory. If ARM decoding reaches or exceeds 1.0x real time, queued audio destroys low latency; measure real-time factor under target load.

## Integrity / provenance

- **Wheel:** PyPI publishes SHA-256 `54efb47dd890e544e9e20f0316413acec7f8680d04ec095c6140ab4e70262704` for the aarch64 wheel. Its `RECORD` entry gives `libvosk.so` SHA-256 `0e9df29f060a93cf3df3263a4d3635e1b75688a5fd84e86ade1599372e3c9597`. Verify the outer PyPI hash before extraction.
- **Model:** the official model list publishes size `41,205,931` bytes and only MD5 `09ab50ccd62b674cbaa231b825f9c1cb`. The model page/JSON provides no SHA-256, and no official `.sha256` sidecar was available. MD5 is useful for accidental-corruption detection but is **not a strong trusted provenance hash**. Download over authenticated HTTPS and pin an internally computed SHA-256 after first trusted acquisition if supply-chain assurance is required.

## Official sources

- Tagged C header/API contract: <https://github.com/alphacep/vosk-api/blob/v0.3.45/src/vosk_api.h>
- Tagged model loader (layout/symbol-table behavior): <https://github.com/alphacep/vosk-api/blob/v0.3.45/src/model.cc>
- Tagged recognizer (streaming/partial behavior): <https://github.com/alphacep/vosk-api/blob/v0.3.45/src/recognizer.cc>
- Tagged Python loader/wrapper: <https://github.com/alphacep/vosk-api/blob/v0.3.45/python/vosk/__init__.py>
- Tagged packaging metadata/build: <https://github.com/alphacep/vosk-api/blob/v0.3.45/python/setup.py>
- Official v0.3.45 release: <https://github.com/alphacep/vosk-api/releases/tag/v0.3.45>
- PyPI 0.3.45 metadata and hashes: <https://pypi.org/pypi/vosk/0.3.45/json>
- Official model catalogue/layout guidance: <https://alphacephei.com/vosk/models>
- Official machine-readable model metadata: <https://alphacephei.com/vosk/models/model-list.json>
- Official model archive: <https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip>
- Official install/audio-format guidance: <https://alphacephei.com/vosk/install>
