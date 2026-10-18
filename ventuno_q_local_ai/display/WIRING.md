# Direct header mounting — no jumper wires

**This supersedes the earlier jumper-wiring plan.** Flo explicitly wants the display plugged directly onto the VENTUNO Q header and authorized disabling Bluetooth.

## Mount the display

1. Shut Ubuntu down cleanly: `sudo poweroff` from the board's terminal (or `ssh -t ventunoq sudo poweroff` from the Mac).
2. Wait for shutdown, then **disconnect all board power sources**. OS shutdown alone does not remove power from the GPIO header. Do not hot-plug the display.
3. Locate **JHAT, the Raspberry Pi-style 40-pin header**. Do not use the Arduino UNO headers or the carrier connectors.
4. Align **display pin 1 with JHAT pin 1** and press its 26-pin socket evenly onto **physical JHAT pins 1–26**. The remaining **14 pins, 27–40, stay uncovered**.
5. Verify both rows are engaged, with no one-row offset or reversal. Identify pin 1 from the PCB marking/documented layout or square solder pad, not from the apparent left/right orientation of a photo. If orientation is unclear, send a photo before applying power.
6. Check that the display PCB does not touch the heatsink, metal connector housings, or other components. Do not force it down if there is a clearance issue; a straight stacking-header extender may be required mechanically, not jumper wiring.
7. Reconnect power and let Ubuntu boot. A lit/white backlight alone is not proof the LCD is initialized.

No pin needs bending, cutting, insulating, or a jumper/pull-up connection. Do **not** make the previous plan's pin-17-to-pin-26 jumper when mounting directly.

## What was configured

- The Bluetooth UART at `/soc@0/geniqup@ac0000/serial@a88000` and its Bluetooth child are disabled in the board's boot device tree. The debug console and Wi-Fi path are unchanged.
- Linux reserves these touch-related pins when its GPIO controller probes:

| Physical JHAT pin | TLMM GPIO | Configured state |
|---:|---:|---|
| 11 / touch IRQ | 85 | GPIO input, no UART output |
| 21 / touch MISO | 25 | GPIO input |
| 26 / touch CS | 88 | GPIO output held high (touch deselected) |

- Bluetooth service is masked. Wi-Fi and SSH were verified working after the verification reboot.
- Touch is **not enabled** as an input device in this first setup; the goal is LCD text/graphics.
- The LCD driver refuses hardware output unless this boot configuration and the kernel's touch-pin reservations are present.

## First picture

After mounting and booting, run on the board:

```sh
cd ~/ventuno-display
python3 display.py check
python3 display.py demo --drive
```

Or tell the assistant that the display is mounted and the board is back online, and it can run the test over SSH.

The program sends ONE test frame and exits. It does not autostart or continuously refresh. Software SPI is slow: a full frame can take tens of seconds or longer, with progress printed every 32 rows.

Expect a landscape `VENTUNO Q` title, colour bars, text and a cyan border. Verify the actual picture; a successful process exit is not proof the LCD displayed it. The unbranded LCD controller remains inferred from the common MPI3501-style design until this physical test succeeds.

If the panel stays white/black or shows incorrect colours/orientation, report the result. Do not install Raspberry Pi `LCD-show` scripts or arbitrarily change GPIO mappings.

## Important for later

- Do not restore Bluetooth while this screen is mounted. Remove power and the display first.
- Kernel-update hooks reapply the direct-header configuration after the vendor's DT update. A firmware reflash or Arduino carrier reconfiguration can still replace it: recheck `python3 display.py check` after such changes, with the display removed before changing the boot configuration.
- The GPIO/pinmux states were verified after a reboot. Firmware/ROM electrical waveforms before Linux were not measured with an oscilloscope.

Sources: [display pinout](https://www.lcdwiki.com/3.5inch_RPi_Display), [VENTUNO JHAT mapping](https://docs.arduino.cc/tutorials/ventuno-q/user-manual/#rpi-40-pin-header).
