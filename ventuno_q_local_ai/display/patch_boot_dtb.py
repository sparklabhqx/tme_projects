#!/usr/bin/env python3
"""Patch only the Monza tree in Qualcomm's combined DTB (Arduino's boot path).

Default mode operates on ordinary files. --apply updates dtb_a with backups.
No raw partition writes, no kernel/GRUB changes, no Wi-Fi DT changes.
"""
import argparse
from datetime import datetime, timezone
import difflib
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

MAGIC = b"\xd0\x0d\xfe\xed"
UART = "/soc@0/geniqup@ac0000/serial@a88000"
TLMM = "/soc@0/pinctrl@f100000"


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def split_trees(data):
    chunks = []
    offset = 0
    while offset < len(data):
        if data[offset:offset + 4] != MAGIC or len(data) - offset < 40:
            raise ValueError(f"Invalid FDT header at {offset}")
        size = struct.unpack_from(">I", data, offset + 4)[0]
        if size < 40 or offset + size > len(data):
            raise ValueError(f"Invalid FDT size at {offset}")
        following = data.find(MAGIC, offset + size)
        end = following if following >= 0 else len(data)
        chunks.append(data[offset:end])  # retain each untouched blob AND its padding
        offset = end
    if not chunks:
        raise ValueError("No DTBs found")
    return chunks


def prop(file, node, name, kind="s"):
    return run("fdtget", "-t", kind, str(file), node, name)


def verify(tree):
    if "arduino,monza" not in prop(tree, "/", "compatible").split():
        raise ValueError("Not the Arduino Monza tree")
    if prop(tree, UART, "compatible") != "qcom,geni-uart":
        raise ValueError("Unexpected UART")
    if prop(tree, UART + "/bluetooth", "compatible") != "qcom,qca2066-bt":
        raise ValueError("Unexpected Bluetooth child")
    if prop(tree, TLMM, "#gpio-cells", "u") != "2":
        raise ValueError("Unexpected GPIO cell layout")


def verify_patched(tree):
    verify(tree)
    for node in [UART, UART + "/bluetooth"]:
        if prop(tree, node, "status") != "disabled":
            raise ValueError("Bluetooth UART not disabled")
    for name, offset, direction in [
        ("ventuno-touch-irq-safe", 85, "input"),
        ("ventuno-touch-miso-safe", 25, "input"),
        ("ventuno-touch-cs-safe", 88, "output-high"),
    ]:
        node = TLMM + "/" + name
        if prop(tree, node, "gpios", "u") != f"{offset} 0":
            raise ValueError("Incorrect touch GPIO mapping")
        if prop(tree, node, "line-name") != name:
            raise ValueError("Incorrect GPIO consumer name")
        properties = run("fdtget", "-p", str(tree), node).splitlines()
        if "gpio-hog" not in properties or direction not in properties:
            raise ValueError("Incorrect GPIO hog direction")
        forbidden = {"input", "output-high", "output-low"} - {direction}
        if any(p in properties for p in forbidden):
            raise ValueError("Conflicting GPIO directions")


def build(data, overlay):
    chunks = split_trees(data)
    with tempfile.TemporaryDirectory(prefix="ventuno-dtb-build-") as temp:
        temp = Path(temp)
        matches = []
        for index, chunk in enumerate(chunks):
            file = temp / f"tree-{index}.dtb"
            file.write_bytes(chunk)
            result = subprocess.run(["fdtget", "-t", "s", str(file), "/", "compatible"],
                                    capture_output=True, text=True)
            if result.returncode == 0 and "arduino,monza" in result.stdout.split():
                matches.append((index, file))
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one Monza DTB, found {len(matches)}")
        index, source = matches[0]
        verify(source)
        target = temp / "patched.dtb"
        subprocess.run(["fdtoverlay", "-i", str(source), "-o", str(target), str(overlay)], check=True)
        verify_patched(target)
        before = run("dtc", "-q", "-s", "-I", "dtb", "-O", "dts", str(source))
        after = run("dtc", "-q", "-s", "-I", "dtb", "-O", "dts", str(target))
        print(f"Combined DTBs: {len(chunks)}; changing only Monza index {index}", flush=True)
        if before == after:
            print("Already configured; no change.", flush=True)
            return data
        print("\n".join(difflib.unified_diff(before.splitlines(), after.splitlines(),
                                            fromfile="before", tofile="after")), flush=True)
        original_size = struct.unpack_from(">I", chunks[index], 4)[0]
        updated = list(chunks)
        updated[index] = target.read_bytes() + chunks[index][original_size:]
        packed = b"".join(updated)
        check = split_trees(packed)
        if len(check) != len(chunks):
            raise ValueError("DTB count changed unexpectedly")
        if any(a != b for i, (a, b) in enumerate(zip(chunks, check)) if i != index):
            raise ValueError("An unrelated DTB was modified")
        return packed


def apply(overlay):
    compatible = Path("/sys/firmware/devicetree/base/compatible").read_bytes().split(b"\0")
    if b"arduino,monza" not in compatible:
        raise RuntimeError("Refusing boot changes on an unrecognized board")
    if os.geteuid() != 0:
        raise PermissionError("--apply requires root")
    backups = Path("/var/lib/ventuno-display/dtb-backups")
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open("/run/lock/ventuno-display-dtb.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with tempfile.TemporaryDirectory(prefix="ventuno-dtb-mount-", dir="/run") as temp:
            mount = Path(temp)
            subprocess.run(["mount", "-t", "vfat", "/dev/disk/by-partlabel/dtb_a", str(mount)], check=True)
            try:
                destination = mount / "combined-dtb.dtb"
                original = destination.read_bytes()
                patched = build(original, overlay)
                if patched == original:
                    return
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                backup = backups / ("combined-dtb-" + stamp + ".dtb")
                with backup.open("xb") as file:
                    file.write(original); file.flush(); os.fsync(file.fileno())
                print(f"Original backup: {backup}", flush=True)
                temporary = mount / ".combined-dtb-ventuno-new"
                with temporary.open("xb") as file:
                    file.write(patched); file.flush(); os.fsync(file.fileno())
                if temporary.read_bytes() != patched:
                    raise IOError("Candidate readback mismatch; original remains unchanged")
                os.replace(temporary, destination)
                os.sync()
                if destination.read_bytes() != patched:
                    raise IOError("Installed DTB readback mismatch; DO NOT REBOOT")
                print("Installed SHA256:", hashlib.sha256(patched).hexdigest(), flush=True)
            finally:
                subprocess.run(["umount", str(mount)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.apply:
        if args.input or args.output:
            parser.error("--apply cannot be combined with --input/--output")
        apply(args.overlay)
    else:
        if not args.input or not args.output:
            parser.error("File-only mode requires --input and --output")
        result = build(args.input.read_bytes(), args.overlay)
        with args.output.open("xb") as file:
            file.write(result)
        print("Candidate SHA256:", hashlib.sha256(result).hexdigest())


if __name__ == "__main__":
    main()
