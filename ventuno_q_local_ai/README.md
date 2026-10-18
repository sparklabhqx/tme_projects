# Local AI on the Arduino VENTUNO Q

Companion code for the TME article *"Local AI on the Arduino VENTUNO Q: Offline Chat Assistant and Live Voice Captions"*. Two projects share one setup, and everything runs on the board's CPU with no cloud account anywhere:

- **Offline chat assistant** – Qwen2.5-1.5B-Instruct (4-bit GGUF) served by llama.cpp on loopback only, with a streaming terminal frontend. Spoken questions go through a local Whisper (base) model.
- **Live voice captions** – Vosk 0.3.45 streaming speech recognition (small English model, about 40 MB) writing large captions to a 3.5-inch 480 x 320 SPI display plugged directly onto the board's 40-pin header.

## Folders

| Folder | What it is |
|---|---|
| `assistant/` | The assistant itself: `assistant.py` and the `assistant` wrapper (server / chat / mic / words modes), `terminal_chat.py`, Whisper and Vosk transcription, the caption layout, the systemd user units, model manifest and build scripts. Deploy to `~/ventuno-assistant` on the board. |
| `display/` | Standalone driver for the Pi-style SPI TFT: bit-banged SPI over libgpiod, optional native C writer, partial-update support, boot device-tree patch that frees the header pins (disables Bluetooth), tests and `WIRING.md`. Deploy to `~/ventuno-display` on the board. |

Each folder has its own detailed `README.md`; the assistant also keeps a `VERIFICATION.md` with the measurements quoted in the article.

## Hardware

- Arduino VENTUNO Q with USB-C power
- USB microphone (plug-and-play class-compliant)
- 3.5-inch SPI display for Raspberry Pi, 480 x 320 (caption project only) – it occupies header pins 1–26
- A computer on the same network for SSH

## Quick start

On the board (Ubuntu 24.04), with network available once:

```sh
# 1. Models + CPU builds of llama.cpp and whisper.cpp (about 1.2 GB download, builds inside Docker)
cd ~/ventuno-assistant
./prepare.sh
python3 prepare-streaming.py      # Vosk library + small English model

# 2. Chat assistant
./assistant server start
./assistant chat                  # type, or /mic 6 to ask by voice; /quit to leave

# 3. Live captions on the display (display project installed first, see display/WIRING.md)
./assistant words --continuous --display
./caption-autostart.sh enable     # optional: start captions at boot
```

The model server binds to 127.0.0.1 only, audio is kept in a bounded RAM queue, and no WAV files or transcripts are written to disk.

## Notes for builders

- Mounting the display requires the boot device-tree change in `display/` that disables Bluetooth; Wi-Fi is unaffected. Read `display/WIRING.md` before plugging anything in, and never power the header while hot-plugging.
- A full 480 x 320 frame over bit-banged SPI takes seconds; the driver sends the first frame while the panel is blanked and afterwards transmits only changed rectangles, which is what makes live captions possible.
- The whole setup was built by a coding agent over SSH. Pointing an agent at this folder and asking it to reproduce or modify the setup is a realistic way to build it yourself.

## License

GNU GPL v2 (see `LICENSE` in each folder). DejaVu fonts under their own license in `assistant/fonts/`.
