# VENTUNO Q standalone SPI status display

Purpose: draw text, colour bars, icons and sensor/status graphics on Flo's 3.5-inch 480x320 Pi-style SPI TFT. **Not an Ubuntu desktop or a framebuffer setup.**

## State of preparation — direct mounting, no wires

Flo rejected jumper wiring and explicitly authorized disabling Bluetooth so the screen can plug directly onto JHAT. **The previous wiring plan is superseded.**

- On the board: `/home/arduino/ventuno-display`; matching Mac project: `/Users/flo/ventuno-q-display`.
- Installed `python3-libgpiod` 1.6.3-1.1build1, `device-tree-compiler`/`libfdt1` 1.7.0-2build1. APT also updated `libpcre2-16-0` to 10.42-4ubuntu2.1. Pillow and GPIO group permissions already existed.
- Disabled only Bluetooth's `a88000` UART and its child in the boot DT; masked `bluetooth.service`. Wi-Fi is untouched.
- Added three kernel GPIO hogs: physical pin 11 / GPIO85 input, pin 21 / GPIO25 input, pin 26 / GPIO88 output-high. They reserve the unused touch signals at GPIO-controller probe rather than relying on a late userspace service.
- Completed a verification reboot with the display disconnected. Wi-Fi/SSH returned; the BT UART platform device and Bluetooth adapters are absent. Debugfs confirms GPIO85 and GPIO25 are inputs in GPIO function 0, and GPIO88 is output-high in GPIO function 0.
- **18 offline tests pass**. Real LCD GPIO output access was first verified at idle `(MOSI=0, CLK=0, CS=1, DC=1, RESET=1)` and released. After Flo mounted the display and powered the board back on, the boot-safety check passed again and `python3 display.py demo --drive` completed its first full 480x320 transfer in **22.3 seconds**. GPIO requests were released afterward; no refresh loop remains.
- The five LCD lines remain available on `f100000.pinctrl` (currently `/dev/gpiochip2`), discovered by label rather than index.
- **Awaiting Flo's visual confirmation/photo of that first test image.** The transfer completed without a software error, which does not prove the actual unbranded LCD displayed it correctly. No automatic LCD drawing service was installed; no MCU flashing or desktop configuration changes.

Read [WIRING.md](WIRING.md) for direct mounting on physical header pins 1–26.

### Subsequent local-AI integration (2026-09-24)

`/Users/flo/ventuno-q-assistant` (board: `~/ventuno-assistant`) now reuses this driver unchanged for a separate-process, partial-update status UI alongside CPU-only local LLM/USB speech transcription. Its real integrated transfer completed without errors and released GPIO; inference printed its answer in 6.18 seconds while the LCD initialized, and the complete command including final display drain took 25.80 seconds. **Visual confirmation is still pending.** The latest transmitted static image replaces the colour bars with **VENTUNO Q | LOCAL AI**, a “What is 2+3?” question and answer **5**. See the assistant's `README.md` and `VERIFICATION.md`; no LCD worker or recording service remains running. All 18 existing driver tests still pass.

### Latest: native userspace transfer acceleration (2026-09-24)

Flo correctly pointed out that changing the wipe direction did not make the transfer fast. The optional **native GPIO-v2 writer** now removes the Python-per-edge loop and updates **only clock/data pins per bit**, rather than rewriting all five pins. It still makes two kernel GPIO ioctls per SPI bit; **this is not hardware SPI or a framebuffer swap**.

Measured on this board:

- Three equivalent 4096-byte transfers with **CS held high** (no LCD data accepted): Python median **0.29018s**, native **0.08350s**, **3.475×** faster.
- Actual synthetic LCD full frame: **6.144s**, versus the original ~22s Python frame.
- Actual current-layout caption replacements: **0.318s / 0.321s** for 7,527 / 7,589 dirty pixels. These are transfer times, not microphone latency. Large updates can still be visibly incremental; **instant replacement is not achieved**. Blanking on every update would flash, so the UI does not do that.

`GPIOBus(backend='auto')` selects `native/libventuno_gpio.so` when present; otherwise it retains the Python backend. An installed native library that fails to load/request/transfer causes an error, **not an unsafe retry or ownership override**. Explicit `backend='python'` or `'native'` is available for diagnostics. `connected_display(blank=True, backend='auto')` still owns exactly one checked context.

The public driver always performs the existing board identity, disabled-Bluetooth-UART and touch-hog checks **before either backend requests pins**. Native code additionally checks the chip label, atomically requests the **same fixed five outputs** with the same idle values, refuses busy lines, and never requests touch/Bluetooth pins. Payload code alters only MOSI/SCLK; CS stays low across all row chunks. Native calls are capped at 4096 bytes to bound signal latency; cleanup returns clock/data low and CS high, then releases the handle. There is no `/dev/mem`, mmap, root helper, kernel module, pinmux/boot change, or vendor-driver replacement.

Build **on the board**, using the already-existing Ubuntu CPU builder, network disabled and no GPIO/device access:

```sh
cd ~/ventuno-display
./build-native.sh
python3 -m unittest -v test_display test_native_gpio
```

The container filesystem/source mount is read-only; only `native/` and temporary compiler storage are writable. No host compiler/packages are installed. Source: `native_gpio.c`, typed coarse-grained ctypes wrapper: `native_gpio.py`. Artifacts are board-only; `native/BUILD.txt` and `native/BUILDER.txt` record provenance. The shared library links only libc.

**32 Python driver/wrapper tests pass**, plus compiled mock-syscall tests covering all 256 SPI byte values, fixed offsets/defaults, wrong-chip/busy refusal, masks, bounds and first-error termination. Real kernel concurrent-owner refusal passed; SIGTERM during a CS-high native transfer exited cleanly in **66ms** and released all lines. Optional explicit probes (only while no live display owner runs):

```sh
python3 benchmark_native.py --drive
python3 verify_native_lifecycle.py --drive
python3 probe_native.py --drive --output new-native-probe.json
```

The last probe intentionally draws synthetic captions; the first two keep CS high. `native-idle-benchmark.json`, `native-probe.json`, and `native-review.md` record results/review. Human acceptance of the improved speed is still pending. A genuinely instant-looking large update needs a much faster display transport; native SPI remains disabled and has not been reconfigured.

### Previous caption integration: hidden startup (2026-09-24)

The historical pending-visibility statements above are superseded: Flo has confirmed readable captions, then rejected the visible top-to-bottom refresh. The caption application now uses a single left-clipped line and narrow left-to-right dirty crops. This driver adds **`connected_display(blank=True)`**: it still performs the normal safety checks, GPIO request, reset and controller configuration, but issues display-off (`0x28`) instead of enabling scanout. GRAM is written while blank; **`lcd.set_visible(True)`** issues display-on (`0x29`) after the initial frame and latest caption are complete. The default `blank=False` preserves existing application/CLI behavior.

This hides the initial ~22-second wipe; it does **not** speed up SPI, control the backlight, or implement hardware scrolling. The UI does not toggle visibility during ordinary updates. No retained-frame cache or reset/safety bypass is used. **21 offline driver tests pass**, including blank/reveal ordering and preservation of safety refusal/GPIO cleanup. No host, boot, Bluetooth, pin assignment, native SPI, or vendor-driver changes. See the assistant project's latest verification for the expiring live session; do not start a second display owner.

## Why software SPI first?

The running `6.8.0-1078-qcom` kernel has `CONFIG_SPI_QCOM_GENI=m`, `CONFIG_SPI_SPIDEV=m`, and GPIO character-device support. However, all SPI controllers are disabled in the running device tree, there are no SPI master devices or `/dev/spidev*`, and `CONFIG_OF_OVERLAY` is not enabled.

The header's native SPI controller is `soc@0/geniqup@9c0000/spi@98c000`, using `qup0_se3` pins 25–28. It remains disabled. The boot change in this setup is limited to the Bluetooth conflict and three touch-pin reservations; enabling hardware SPI is a separate task and would also need to account for the MISO GPIO hog.

The fallback bit-bangs SPI mode 0 through Python/libgpiod (~22 seconds/full frame). The new optional compiled GPIO-v2 edge loop lowers the measured frame transfer to ~6.1 seconds, still nowhere near the seller's advertised 20 fps. Small partial updates remain essential. Hardware SPI is a separate, not-yet-authorized board-configuration task.

## Connect first

**Read [WIRING.md](WIRING.md).** Shut down and remove power, align pin 1, and plug the display's 26-pin socket onto JHAT physical pins 1–26, leaving pins 27–40 uncovered. No wires or pin modifications are required. The boot configuration now keeps the directly connected touch IRQ/MISO as inputs and touch CS high. Touch remains inactive for this initial LCD-only test.

The exact unbranded LCD controller is not proven by the seller. This implementation targets the common ILI9486 + shift-register MPI3501/Waveshare/PiScreen design matching the photograph and SPI specification. It may require adjustment for a different clone.

## Commands

```sh
ssh ventunoq
cd ~/ventuno-display

# Read-only availability check; no outputs requested:
python3 display.py check

# Offline tests; no physical GPIO opened:
python3 -m unittest -v test_display

# Generate a new PNG preview; never touches GPIO:
python3 display.py demo --preview my-preview.png

# ONLY after the powered-off header mounting has been checked, draw one frame:
python3 display.py demo --drive

# Draw a custom text frame:
python3 display.py text 'Temperature: 23.4 C' --drive

# Draw your own exactly 480x320 PNG/JPEG:
python3 display.py image status.png --drive
```

Existing preview files are not overwritten. `direct-header-preview.png` is a software rendering only, not a photograph of the LCD. Nothing records from the microphone or camera.

`--drive` requests only these five VENTUNO GPIO offsets:

| Signal | Physical JHAT pin | TLMM offset |
|---|---:|---:|
| MOSI | 19 | 26 |
| SCLK | 23 | 27 |
| LCD_CS | 24 | 28 |
| D/C | 18 | 106 |
| RESET | 22 | 107 |

The Python LCD driver never requests GPIO85, GPIO25 or GPIO88: those are reserved by the kernel DT GPIO hogs. It refuses `--drive` unless the UART/BT DT nodes are disabled, the UART is not bound, and the expected GPIO hog consumers/directions are present. Offsets are NOT Raspberry Pi BCM numbers. It also verifies the known `arduino,monza` compatible string before GPIO access.

## Application API / smaller updates

A program can retain ownership of the LCD and update a small area instead of redrawing the entire screen:

```python
from PIL import Image, ImageDraw
from display import connected_display, render

with connected_display() as lcd:
    lcd.show(render())  # one slow full-frame initialization
    tile = Image.new('RGB', (300, 40), '#111827')
    ImageDraw.Draw(tile).text((0, 0), 'Example sensor: 23.4 C', fill='white')
    lcd.show(tile, x=20, y=190)  # a much smaller transfer
```

For a first frame without a visible top-to-bottom wipe:

```python
with connected_display(blank=True) as lcd:
    lcd.show(render())       # ~6s native / ~22s Python, hidden; no backlight switching
    lcd.set_visible(True)    # reveal only the fully prepared frame
    # Thereafter send small dirty crops without toggling visibility.
```

Values above are examples, not real sensor readings. The context manager resets/initializes the LCD when opened and releases its GPIO requests when closed. If another application owns a required GPIO, the request fails; it does not override that consumer.

The test frame must be visually checked: red/green/blue bars, complete border, text, correct orientation. Since the LCD has no usable readback on this interface, a successful transfer cannot confirm it displayed anything.

## Boot configuration, persistence and recovery

`direct-header.dts` is applied offline to the Monza component of the existing `combined-dtb.dtb` on the FAT `dtb_a` partition. This follows the combined-DTB mechanism used by Arduino's official `arduino-linux-config` tool, not a live/runtime overlay and not a GRUB/kernel-image modification.

`patch_boot_dtb.py` requires exactly one root-compatible `arduino,monza` DTB, verifies the UART/Bluetooth compatibles and GPIO layout, preserves the other component DTBs byte-for-byte, validates the result, backs up the original, writes a temporary file, then renames/syncs and verifies readback. The canonical before/after diff was reviewed: only two `status` properties and three GPIO hog nodes changed. This board's bundle contains 20 trees; Monza is index 16 and the other 19 are unchanged. The patch is idempotent.

Installed root-owned files:
- `/opt/ventuno-display/patch_boot_dtb.py`
- `/opt/ventuno-display/direct-header.dts` and `.dtbo`
- `/etc/kernel/postinst.d/zzzz-ventuno-display`
- `/etc/kernel/postrm.d/zzzz-ventuno-display`

The hooks run after Qualcomm's `zzz-update-dtb`, preserving this configuration across normal kernel installation/removal. The installed hook was tested after reboot and correctly made no changes to the already patched tree. Do not silently ignore a hook failure, reflash firmware, or run Arduino carrier reconfiguration with the screen mounted: those operations can replace the boot tree. Recheck configuration afterward before reconnecting the screen.

Original settings: `/var/lib/ventuno-display/setup-before.json` (Bluetooth was enabled/active).

Original boot-tree backup:
`/var/lib/ventuno-display/dtb-backups/combined-dtb-20260924T182916672736Z.dtb`

Mac copy: `backups/combined-dtb-before-direct.dtb`. Previous project version is archived under `backups/before-direct-header-*.tar.gz`; a matching pre-change project archive is in the board user's home.

Installed combined-DTB SHA256 for this kernel/image:
`a453115bea4c04aa36ae992affc19e2d81a395289ecd8edf90ac7751b1c5fe9e`

To restore Bluetooth, **first shut down, remove power and remove the display**. Then remove/disable the two preservation hooks, restore a matching boot-tree backup to the `dtb_a` partition (sync/unmount), unmask/enable Bluetooth and unblock its rfkill state, then reboot. Do not restore an old whole-tree backup over a different kernel's/current carrier configuration without review. The debug console (`99c000.serial`, ttyMSM0) and WLAN PCIe configuration were not changed.

There is no userspace header-guard daemon. An early prototype was discarded because stopping BlueZ/rfkill or unbinding the UART in a late service would not prevent its initial Linux boot-time pinmux claim. These checks verify Linux's booted configuration, not oscilloscope measurements of very early ROM/firmware pin waveforms.

## Protocol notes and attribution

Unlike a plain 8-bit SPI ILI9486 module, the Pi display has shift registers in front of a 16-bit parallel LCD interface:

- Command: `00 command`, D/C low.
- Every parameter byte: `00 parameter`, D/C high.
- RGB565 pixel: `high-byte low-byte`, no additional padding.
- Mode 0, MSB first, active-low CS. D/C changes with CS high.
- CS is held throughout all chunks of a pixel transfer; pixels are never split into separately selected 8-bit transfers.
- Landscape MADCTL is initially `0xE8`; pixel format is `0x55`.

The initialization sequence is adapted from upstream Linux's ILI9486 support, with the explicit `B0=00` parameter used by its PiScreen-matched fbtft implementation. `display.py` is GPL-2.0-or-later.

Sources:
- https://www.lcdwiki.com/3.5inch_RPi_Display
- https://github.com/torvalds/linux/blob/v6.8/drivers/gpu/drm/tiny/ili9486.c
- https://github.com/torvalds/linux/blob/v6.5/drivers/staging/fbtft/fb_ili9486.c
- https://docs.arduino.cc/tutorials/ventuno-q/user-manual/#rpi-40-pin-header

Do not use a Raspberry Pi `LCD-show` installer or the similarly named KeDei V6.3/MPI3501 3-wire protocol. Those are not this board's configuration or the protocol implemented here.
