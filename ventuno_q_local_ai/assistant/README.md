# VENTUNO Q local voice/text assistant

Board: `/home/arduino/ventuno-assistant` · Mac source: `/Users/flo/ventuno-q-assistant`.

**Local CPU baseline, not an NPU performance demo.** Qwen2.5-1.5B-Instruct Q4_K_M runs in llama.cpp; multilingual Whisper base runs in whisper.cpp. Inference uses the board, not the Mac or cloud. Small models can give wrong answers and Whisper can hallucinate over noise. This is a text assistant, not an agent: it cannot execute commands or control hardware.

**Current display:** two equally large **34px bold caption lines**, word-wrapped at 21 characters each, on an ink-dark canvas. A static signal emblem, corner brackets, side ticks and circuit-style edge accents add character without animation. Only **Active / Inactive** appears outside the captions; no titles, instructions or engine labels. Flo confirmed the four-second clearing works; the new two-line/decorated appearance still needs visual feedback.

**Idle clearing:** in fast `words` mode, captions clear after **four seconds without new transcription progress**. The Active / Inactive indicator stays visible; fresh speech starts with no old caption context. Repeated partials and unchanged finals do not restart the timer. Recognition and complete terminal transcripts continue unchanged.

**Transfer speed:** the existing native GPIO writer measured **3.475× faster** than Python; earlier single-row synthetic replacements took **0.318–0.321 seconds**. Two changed rows can require more transfer time; this is not instant/atomic replacement. Ordinary appends change only the active row. Decoration never joins the live dirty rectangles. Startup stays blank while the initial frame is composed. Camera/desktop/touch remain disabled.

## Live-caption autostart — enabled on 2026-09-25

At Flo's explicit request, **`ventuno-captions.service` is enabled at boot and currently running**. The existing lingering `arduino` user manager starts it without an SSH/desktop login, after PipeWire and WirePlumber. **The named USB microphone stays on until this service is stopped**; this is not the former expiring ten-minute session. It runs local English Vosk transcription only, with no LLM answers. The two large caption rows, static decoration and four-second idle clearing are unchanged.

```sh
cd ~/ventuno-assistant
./caption-autostart.sh status
./caption-autostart.sh stop       # microphone/display off now; boot opt-in remains
./caption-autostart.sh start      # resume now
./caption-autostart.sh disable    # stop now AND disable future boot capture
./caption-autostart.sh enable     # explicitly enable at boot AND start now
```

From the controlling computer, for example:

```sh
ssh ventunoq 'cd ~/ventuno-assistant && ./caption-autostart.sh stop'
# Use "disable" instead of "stop" to remove boot autostart as well.
```

**Stop this service before using the terminal AI/other microphone or LCD commands.** They share the existing exclusive frontend lock; nothing overrides another owner. Resume with `start` when finished. The LLM/model configuration is unchanged and its service remains disabled for boot.

The service runs `./assistant words --continuous --display`: one persistent recorder/recognizer/GPIO worker, **not a ten-minute restart loop**. Explicit `--continuous` is new; ordinary `words` still defaults to 60 seconds and `--seconds` remains 1..600. Only streaming mode accepts an unlimited duration; bounded Whisper behavior is unchanged. `--continuous` and `--seconds` are mutually exclusive. In continuous display mode a dead LCD worker stops microphone capture instead of silently continuing headless.

Before capture, read-only checks validate the existing Bluetooth-UART/touch-hog/GPIO safety configuration, the named USB source and font rendering. Late USB/audio availability and runtime failures retry after 15 seconds; no GPIO safety bypass. A 768 MiB service memory limit protects the board. Graceful stop signals the parent first (`KillMode=mixed`, 55-second shutdown allowance), so capture closes before the worker drains its four-second deadline and releases GPIO. The usual hidden initial frame occurs only at startup/recovery, not periodically.

**Privacy:** audio stays in the bounded process-RAM queue; no WAV files. The autostart unit sends transcript stdout to `/dev/null`, so it creates no transcript log. Only operational status/errors go to the local system journal (rate-limited); core dumps are disabled. This differs from the older, explicitly bounded `live-session.sh` wrapper below, whose transcript/status files are private temporary RAM files. View operational logs with `journalctl --user -u ventuno-captions.service -n 30 --no-pager`.

Boot enablement/dependencies and real start/stop/restart were verified **without rebooting**. No device-tree, hardware-SPI, Bluetooth, driver or host-package changes were made. Never restore Bluetooth while this display is mounted.

## Readable terminal AI chat from the MacBook

Double-click **`~/Desktop/VENTUNO-AI.command`**, or run:

```sh
~/Desktop/VENTUNO-AI.command
# Project copy: /Users/flo/ventuno-q-assistant/ventuno-ai.command
# SSH fallback: VENTUNO_HOST=ventunoq-ip ~/Desktop/VENTUNO-AI.command
```

This opens a **real Terminal/SSH chat**, not a video/demo renderer. The actual board LLM streams its answers with simple speaker labels, blank lines and word wrapping (up to 84 text columns, reduced for narrow windows). No raw metric JSON by default. Model text, paragraphs, code fences and indentation stay text; nothing is executed. Wrapping buffers at most one word (bounded for long words), with no artificial typing delay or replay. The launcher starts with a fresh visible terminal screen; it does not change Terminal profiles/fonts. Press Command-+ in Terminal if you want larger text.

- Type a message and press Enter. `/new` forgets the bounded conversation context.
- `/help` lists commands; `/clear` clears the visible screen without forgetting context.
- `/stats` toggles a small timing line. Errors, cancellation and response-limit warnings are **never hidden**.
- `/quit` or Ctrl-D exits. Ctrl-C during a reply cancels that reply without committing it to history; Ctrl-C at the prompt exits.
- The launcher starts the existing local model service if necessary and **stops it on exit only if this chat started it**. A model already running is reused and left running. `/stop` explicitly unloads it and exits either way. Handled SSH disconnect/SIGTERM also clean up an owned model; SIGKILL/power failure cannot guarantee cleanup.

This shortcut is **text only**: no microphone, LCD/GPIO, cloud calls, tools, saved transcripts or persistent input-history file. It uses the existing frontend lock and refuses concurrent caption/microphone frontend ownership instead of stopping that session. LLM boot autostart remains disabled. Stop the caption-autostart service first if it owns the shared session. The previous `./assistant chat` and voice commands remain available.

On the board directly:

```sh
cd ~/ventuno-assistant
python3 terminal_chat.py --start-server
# Optional: --plain (no ANSI), --debug (timings), --width 70, --max-tokens 384
# Default response budget 256 tokens; allowed range 1..512.
# Optional --clear-screen gives the desktop launcher's fresh-screen behavior.
```

Terminal styling is minimal; `NO_COLOR` disables color, and piped/dumb-terminal output has no control sequences. The transport, loopback-only endpoint, 180-second response deadline and bounded chat history reuse the existing assistant client. A small model can still be wrong; this UI does not improve the model's accuracy.

## Live words ONLY (no answers) — faster streaming mode

```sh
cd ~/ventuno-assistant
./caption-autostart.sh stop       # pause the always-on service before manual capture
./assistant words --seconds 600 --display
# Ctrl-C stops. No LLM server is needed or called.
# English only; bounded default 60s, --seconds accepts 1..600.
# Explicit opt-in for no duration limit: ./assistant words --continuous --display
```

This uses a **persistent local Vosk recognizer**, not repeated Whisper clips. Continuous PCM audio is fed in **100ms frames**. Real provisional words update as recognized; they are not a completed sentence animated to look live. Earlier words can revise, and a few words can arrive together. Terminal partials overwrite the current line on a TTY; pipe/log output labels each hypothesis `[partial]` or `[final]`. The LCD shows **two word-wrapped rows of up to 21 characters each**, both full-sized—not a small context line. Text fills the first row, then the second; the upper row stays fixed while the lower fills. On overflow into a third row, the newest two whole rows replace the old pair without animated scrolling. Long words hard-split rather than run offscreen. Speech continues across finalized utterances without a forced new line. Finalization itself causes no redraw. Genuine provisional corrections replace the active hypothesis, not append duplicates; a retraction restores the bounded finalized layout. Keeping whole wrapped rows rather than an arbitrary 42-character suffix avoids reflowing both lines on every word. Complete transcripts remain in the terminal, not limited to the LCD viewport.

**Active means the microphone session is on**, not voice activity; it does not pulse or toggle during silence. Normal stop/error cleanup switches to Inactive; fast-mode captions remain only until their original four-second deadline. The worker then clears the caption and releases GPIO, even if no new mailbox message arrives. This is based on recognized text progress, not a microphone energy/VAD threshold. LCD publications retain a **250ms minimum pause after each completed target snapshot**. Changed caption pixels are split into **at most 21px-wide strips**, sent left-to-right without erasing first. No interpolated sliding/typewriter frames or background animation are generated; only real recognition snapshots are drawn. ASR and terminal partials remain unthrottled.

The one initial full-frame transfer measured **6.144 seconds with the native backend** (the Python fallback still takes ~22 seconds). Scanout stays **blank** until the frame and one latest caption snapshot are complete; only then is the picture revealed. It is not an instant startup, hardware SPI, or backlight control. The native writer speeds up the userspace edge loop and avoids redundant writes to stable pins; it does not add a framebuffer swap. During normal captioning there are no display-off/on cycles or full-screen clears. An overflow, correction or expiry may change both rows and still costs real SPI transfers, so this is not instantaneous replacement or a zero-flicker guarantee. The UI deliberately does not blank on every update to disguise that delay. See the adjacent display project's README for native build, benchmarks and remaining hardware-SPI limitations.

Generate exact 480×320 **software previews**, with synthetic text and no GPIO access:

```sh
python3 preview_captions.py
# assistant-preview.png, caption-inactive-preview.png,
# caption-overflow-preview.png, caption-idle-preview.png
```

The three bundled `fonts/*.ttf` files are unchanged DejaVu fonts copied from the board, with `fonts/LICENSE-DejaVu.txt`. This makes font metrics reproducible on Mac and Ubuntu without host package installation. Each line measures **429.84px** for 21 characters, inside 436px. The two separate 440×52 tiles start at y=102 and y=158; static decoration is kept outside them.

On the board's 2.8815-second synthetic English clip, the first partial **“what”** appeared after **0.4 seconds of audio**, followed by ten changing hypotheses. Decoding took **1.045s** total CPU wall time versus about **5.8s** for Whisper base; model load was 0.586s, peak process RSS ~160 MiB. This is not a guarantee of live microphone/LCD latency. The small model trades accuracy for speed, has a limited English vocabulary and no native punctuation; it confused “two” with “to” in that test.

The ASR and audio queue stay in process RAM; this mode creates **no WAV files**. A bounded two-second queue prevents runaway lag. Dropped frames are explicitly reported and reset the recognizer rather than pretending continuity. No network calls, NPU acceleration, cloud inference, or LLM answers are involved.

The previous multilingual Whisper mode is retained for better accuracy/language coverage:

```sh
./assistant live --seconds 600 --language de --display
# Six-second chunks + 0.5s overlap, roughly 6–12s latency; NOT word streaming.
```

For a temporary session that survives SSH logout:

```sh
./live-session.sh start 600 en      # defaults to live words; display on; 10min capture
# For chunked German instead: stop first, then ./live-session.sh start 600 de whisper
./live-session.sh status
# Watch the temporary transcript over SSH:
tail -f "$XDG_RUNTIME_DIR/ventuno-live/transcript.log"
./live-session.sh stop
```

This is a transient, expiring user unit, **not boot autostart**. Word streaming holds audio only in process memory; Whisper's temporary audio chunks and ASR intermediates are removed after decoding. Only this background wrapper buffers transcript/status text in the private RAM-backed user runtime directory so SSH can view it; systemd removes that directory when the session exits. The foreground command does not create transcript logs. On normal timeout, pending chunks finish after the microphone stops; Ctrl-C/stop cancels immediately and closes the microphone before draining the display. LLM answers are not generated. Terminal scrollback remains visible. Fast-mode LCD captions expire after four idle seconds, including during normal shutdown; other modes without an explicit caption deadline retain their previous behavior. Only the text region is cleared, not the whole screen.

## Start and use

```sh
ssh ventunoq                        # fallback: ssh ventunoq-ip
cd ~/ventuno-assistant
./caption-autostart.sh stop       # free the shared frontend lock for interactive AI
./assistant server start
./assistant ask 'Explain what a microcontroller does in two sentences.'
./assistant mic --seconds 6 --language en
./assistant mic --seconds 6 --language de --confirm
./assistant chat                   # text and /mic in the same conversation
```

In chat:

- Type a prompt and press Enter. Responses stream immediately to the terminal.
- `/mic` records six seconds **from the USB microphone on the board**, not the Mac.
- `/mic 10` records ten seconds; the allowed range is 1–30 seconds.
- `/language de`, `/language en`, or `/language auto` selects ASR language. A known language is more reliable for short recordings; English is the default.
- `/new` forgets the in-memory conversation. History is deliberately short and bounded.
- `/quit`, Ctrl-D, or Ctrl-C ends the frontend. Ctrl-C during recording/inference cancels that session and cleans up children/audio.

Recording now also starts automatically at boot through the explicitly enabled caption service above. Stop/disable that service when continuous microphone capture is not wanted. Manual recording starts with `mic`, `/mic`, or the transcription-only `live` / `words` modes; manual capture remains bounded unless `words --continuous` is explicitly selected. One frontend session at a time owns the microphone/display. `--confirm` on the one-shot `mic` command lets you review a transcript before sending it to the **local** LLM.

### Attached status display

```sh
./assistant chat --display
# Or directly from the Mac:
ssh -t ventunoq 'cd ~/ventuno-assistant && ./assistant chat --display'
```

`--display` explicitly opts into GPIO output. Without it, no display driver is opened. Wait for `[display] Initial frame sent` before your first `/mic` if you want that listening state to be visible. The terminal does not wait for the LCD.

A **separate process** owns one `connected_display()` context for the entire session. In transcription mode it sends the initial frame while scanout is blank, reveals it once complete, then sends only changed text-column crops. There is a one-snapshot shared mailbox, no unbounded update queue, no full-frame animation, and no token-by-token LLM drawing. Streaming ASR does update genuine partial words using only changed rectangles. The worker finishes one immutable small snapshot, then takes the latest update; it does not continually restart at row zero and starve later rows. In transcription modes only captions and Active / Inactive appear; the complete transcript stays in the terminal. The separately invoked legacy assistant mode retains its question/answer layout; the **complete answer is always in the terminal**. Brief states can be skipped/coalesced because the panel is slow. Closing a display session can take up to 40 seconds to finish initialization/final updates; fast mode also drains its remaining caption deadline (at most four seconds). Microphone capture and inference have already finished/been cancelled.

States include listening, transcribing, recognized, thinking, response, and errors. Driver failures are reported and leave terminal inference usable. A second GPIO owner is never overridden.

The existing driver at `~/ventuno-display/display.py` retains all boot-safety checks. **Do not restore Bluetooth while mounted.** No SPI/DT/vendor-driver changes were made for this assistant. Touch remains inactive. This is not an Ubuntu desktop. Do not run a separate `display.py --drive` command while the assistant owns the LCD.

### Non-interactive SSH and existing WAV files

```sh
ssh ventunoq 'cd ~/ventuno-assistant && ./assistant ask "What is 2 plus 3?"'
ssh ventunoq 'cd ~/ventuno-assistant && ./assistant mic --seconds 6 --language en'

# On the board: mono PCM16, 16 kHz, at most 30 seconds.
./assistant file /path/to/input.wav --language en
# The caller-owned input file is NOT deleted.
```

The LLM input subcommands (`ask`, `mic`, `file`, `chat`) accept `--max-tokens 1..512` (default 192) and `--display`. A token-limit warning means the model reached the configured response cap; ask it to continue.

## Stop / restart / diagnostics

```sh
# /quit or Ctrl-C closes the frontend and its LCD/microphone children.
./assistant server status
./assistant server stop
./assistant server start

systemctl --user status ventuno-llm.service
journalctl --user -u ventuno-llm.service -n 50 --no-pager
ss -ltnp | grep ':8081'
wpctl status -n
cd ~/ventuno-display && python3 display.py check   # only when no display owner runs
```

The user service is installed but **not enabled for boot/login autostart**. It can remain running between SSH commands to avoid reloading the model; this does not listen to the microphone or own GPIO. After a reboot, run `server start` again. `loginctl enable-linger arduino` was required and applied (without sudo) because only the GDM greeter, not an Arduino desktop session, was logged in. This preserves the user manager and an explicitly started server after the last SSH logout. Linger by itself does **not** enable services; the separate caption unit is now explicitly enabled for boot, while the LLM is not. To undo linger later: first `./caption-autostart.sh disable`, stop the LLM, then `loginctl disable-linger arduino`. PipeWire/WirePlumber provide capture in SSH sessions.

The API binds **only `127.0.0.1:8081`**. No web UI or built-in tools are enabled. To use the local API from the Mac, keep the board binding unchanged and optionally use `ssh -N -L 8081:127.0.0.1:8081 ventunoq`. Other local board users can reach this unauthenticated loopback API; do not publish it to the LAN.

## Privacy / local-only boundaries

- Preparation downloads public source, model, and container files. Runtime commands never call the preparation script or download anything.
- The Python client uses a fixed numeric loopback address via `http.client`, ignoring proxy environment variables and refusing redirects. No cloud SDK or fallback exists.
- llama-server is started with explicit local model path, `--offline`, `--device none`, and zero GPU layers. Both runtimes are native CPU-only builds with CUDA/Vulkan/Hexagon disabled. `whisper-cli` additionally gets `--no-gpu`.
- The microphone is selected by the persistent PipeWire name `alsa_input.usb-C-Media_Electronics_Inc._USB_PnP_Sound_Device-00.analog-mono`. A missing source fails rather than silently selecting another default. Numeric card/node IDs are never hard-coded.
- Audio and ASR JSON are in a private mode-0700 directory on **verified `/dev/shm` tmpfs**, deleted before LLM inference and on handled errors/signals. The board has no swap. No persistent conversation/audio history is implemented. The optional live background wrapper buffers transcript text privately in RAM until it exits; terminal scrollback retains what you intentionally display. Fast-mode captions normally auto-clear; abrupt termination or hardware failure cannot guarantee erasing a retained LCD image.
- SIGKILL bypasses Python cleanup. Any abandoned `ventuno-audio-*` tmpfs directory would survive until manually removed or rebooted, not across reboot. Inspect it only after ensuring no assistant is running. Normal cancellation is tested.
- Inference processes have no command-execution tools. Do not treat transcription as authorization for future automation.
- The simple audio-energy check is a **silence guard, not a VAD or an accuracy guarantee**. Use `--confirm`, speak clearly, and check the recognized text.

## Reproduce preparation

Pillow, libgpiod, PipeWire tools, Python 3.12, Git, Curl, and Docker were already available. No host packages were installed or upgraded; no sudo password was needed. A clean Ubuntu 24.04 **build container** received the compiler/CMake/Ninja packages. The resulting native binaries run directly on the board without a running container.

```sh
# Copy this project to ~/ventuno-assistant, preserving executable bits.
cd ~/ventuno-assistant
./prepare.sh                       # explicit network access; roughly 1.2 GiB model download
python3 prepare-streaming.py        # optional Vosk word streaming: ~42MB additional download
./install-user-service.sh          # installs user unit; does NOT start or enable it
loginctl enable-linger arduino     # keep explicitly started server across SSH disconnects
./assistant server start
python3 -m unittest -v test_assistant test_live_transcribe test_word_transcribe test_caption_page test_caption_idle test_caption_layout test_terminal_chat test_caption_autostart
(cd ~/ventuno-display && python3 -m unittest -v test_display test_native_gpio)
```

The optional streaming preparation pins Vosk 0.3.45's official aarch64 wheel by PyPI SHA-256 and the official 39.3 MiB `vosk-model-small-en-us-0.15` archive by published size/MD5 plus our SHA-256 pinned after HTTPS acquisition. The publisher does not supply an independent SHA-256 for that model. The native C API is loaded with stdlib `ctypes`, not the dependency-heavy Python wrapper. A missing `libatomic.so.1` was copied **privately into `runtime/vosk`** from the existing Ubuntu build container; no host library was replaced or package installed. Exact artifact hashes/provenance are recorded in `runtime/vosk/artifacts.json`.

`models.json` pins publisher, revision, exact size, and SHA-256. Downloads use `.part` files and are only renamed after hash verification. Existing valid models are reused. The Git sources are pinned to:

- llama.cpp v0.5.0: `7fe450e19305b828c199d602c23a8337aaa1f03b`
- whisper.cpp v1.9.4: `927cfce34f31707e17f2bff35c349632fb9e2c3a`

The Ubuntu base image digest is pinned in `Dockerfile.build`; APT build-dependency versions come from its current repositories, so this is reproducible source/model configuration, not a claim of bit-identical rebuilds. Models occupy about 1.2 GiB; source/build directories and Docker build cache take additional space. Do not run a blanket Docker prune: the preinstalled Arduino images belong to other applications.

The preinstalled Arduino NPU runner image was inspected in an isolated, read-only container with no device access. Its missing-device FastRPC error is **not evidence that the board NPU is broken**. Its package database had an unmet firmware dependency, so no repair/upgrade was attempted; a clean Ubuntu build image was used instead. The installed vendor image and host drivers were left intact.

## Verification

See `VERIFICATION.md` for real board measurements and the distinction between synthetic speech, microphone capture, and human acceptance of the newly redesigned appearance. Older sections describing unconfirmed LCD visibility are historical. `fixtures/question-en.wav` and `question-de.wav` are **synthetic, non-personal test questions**, generated offline on the Mac using installed voices; they are not USB microphone recordings.

```sh
./assistant file fixtures/question-en.wav --language en --max-tokens 32
./assistant file fixtures/question-de.wav --language de --max-tokens 32
```

`research.md` contains public-source research and future NPU options, not instructions already executed. Its generic native `apt install` examples are superseded here by container-only builds. Generic GGUF support does **not** prove NPU use. Current Qualcomm alternatives include chipset-specific QNN/QAIRT Whisper assets and Q4_0/compiled LLM artifacts, but none is represented as tested/accelerated by this prototype.

## Files

- `assistant.py`, `assistant`: frontend, capture, ASR, streaming loopback LLM client.
- `terminal_chat.py`, `test_terminal_chat.py`: readable text-only terminal chat, bounded streaming word wrap, opt-in timings, safe model lifecycle and regressions.
- `ventuno-ai.command`: Mac SSH launcher; executable copy at `~/Desktop/VENTUNO-AI.command`. No local model or microphone capture.
- `live_transcribe.py`, `live-session.sh`: ASR-only capture and optional expiring background session.
- `ventuno-captions.service`, `caption-autostart.sh`, `test_caption_autostart.py`: explicitly enabled continuous boot captions, safe lifecycle/readiness/privacy controls and regressions.
- `test_live_transcribe.py`: ASR-only routing, bounded queues, overlap and cleanup tests.
- `vosk_stream.py`, `word_transcribe.py`, `prepare-streaming.py`: persistent native streaming ASR, real partial captions, explicit public preparation.
- `caption_page.py`: bounded finalized wrapped layout plus replaceable partial, two rows, and a four-second monotonic activity deadline. `rows=1` preserves the old tape for compatibility/tests.
- `test_word_transcribe.py`, `test_caption_page.py`: full terminal transcripts, no-LLM streaming, bounds, corrections, finalization, dirty-region and real spawned-worker regressions.
- `status_display.py`: isolated, coalescing worker; narrow left-to-right crops, hidden startup, exact diff baseline, and optional caption-deadline enforcement during idle/startup/shutdown.
- `test_caption_idle.py`, `idle-review.md`: expiry/late-final/fresh-speech/empty-queue/shutdown regressions and bounded source-only review.
- `test_caption_layout.py`, `two-line-review.md`: wrapping/finalization/overflow, two-row clearing, bounded committed state, decoration isolation and two-line design review.
- `preview_captions.py`, `fonts/`: reproducible GPIO-free synthetic previews and licensed font assets.
- `caption-redesign-review.md`, `ticker-review.md`: bounded Sparky reviews; no credentials or board access.
- `server.sh`, `ventuno-llm.service`, `install-user-service.sh`: explicit server lifecycle.
- `models.json`, `prepare.sh`, `Dockerfile.build`: pinned, checksum-verified preparation.
- `test_assistant.py`: offline tests with mocked hardware/processes and a real spawned fake UI worker.
- `runtime/`, `models/`, `sources/`: generated **on the board**, not duplicated onto the Mac.

The adjacent GPL-2.0-or-later LCD driver supports `connected_display(blank=True)` and `lcd.set_visible(True)` for hidden startup, and an optional compiled GPIO-v2 writer (`native_gpio.py`, `native/libventuno_gpio.so`). The native writer is built offline using the existing container, not host packages; all GPIO/boot-safety checks and exclusive ownership remain mandatory. The UI logs the chosen backend and first-frame duration. Deploy the matching driver and native assets together. Project code is provided under GPL-2.0-or-later; see `LICENSE`. Model and upstream runtime licenses remain their respective publishers' licenses. Camera and speaker setup are deliberately outside this prototype.
