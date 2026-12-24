#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Boot a Vilna-Live ISO in QEMU and say whether it reached a desktop.

The nightly check of ``image/docs/nightly-qemu.md``. It starts QEMU with UEFI
(and KVM when ``/dev/kvm`` is there), takes a screenshot through QMP every few
seconds and watches the serial log, then decides:

* PASS: the last screenshots are rich (many colours, mostly not black) and
  stable, the machine was not reset more than ``--max-resets`` times, QEMU
  was still running, and no ``--forbid`` pattern appeared on the serial line;
* FAIL: otherwise, with the reason.

It needs only the Python standard library and QEMU. It sends nothing anywhere
and writes only into ``--out``: ``report.json``, ``last.png`` (the last
screenshot) and ``serial.log``. A guest that never writes to the serial line
is judged by the screen alone; ``--expect`` adds a pattern that must show up.

    qemu_smoke.py Vilna-Live.x86_64-1.2.3.iso --out smoke-out
    qemu_smoke.py --self-check        # no QEMU: the verdict logic on fake frames

What is not covered: the checks inside the guest (``systemctl --failed``,
``plan.json``). The image has no agent for that yet; the screen is a coarse
signal, enough to catch an image that no longer boots to the installer.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

# "-bios" needs one image with code and variables in it: a CODE-only split
# file (OVMF_CODE_4M.fd of Ubuntu 24.04) is refused with "could not load".
OVMF_CANDIDATES = (
    "/usr/share/qemu/ovmf-x86_64.bin",
    "/usr/share/ovmf/OVMF.fd",
    "/usr/share/OVMF/OVMF_CODE.fd",
    "/usr/share/edk2/ovmf/OVMF_CODE.fd",
    "/usr/share/edk2/x64/OVMF_CODE.fd",
)

# Lines on the serial console that mean the boot is broken.
DEFAULT_FORBID = (
    r"Kernel panic",
    r"emergency mode",
    r"Failed to start .*(gdm|vilna-installer)",
    r"Dependency failed for .*(Graphical Interface|Multi-User)",
)

RICH_COLOURS = 64  # distinct colours a desktop frame has at least
RICH_NOT_BLACK = 0.30  # share of pixels that are not near black
STABLE_FRAMES = 3  # last frames that must all be rich and alike
SAME_FRAME = 0.02  # share of sampled pixels that may differ between two "alike" frames


@dataclass
class Frame:
    width: int
    height: int
    colours: int  # distinct colours among the sampled pixels
    not_black: float  # share of sampled pixels that are not near black
    sample: bytes  # a small fingerprint of the picture, to compare frames

    @property
    def rich(self) -> bool:
        return self.colours >= RICH_COLOURS and self.not_black >= RICH_NOT_BLACK


def parse_ppm(data: bytes) -> tuple[int, int, bytes]:
    """The pixels (RGB, 3 bytes each) of a binary PPM (P6) as QEMU writes it."""
    tokens: list[bytes] = []
    pos = 0
    while len(tokens) < 4:
        while pos < len(data) and data[pos : pos + 1].isspace():
            pos += 1
        if data[pos : pos + 1] == b"#":
            while pos < len(data) and data[pos : pos + 1] != b"\n":
                pos += 1
            continue
        start = pos
        while pos < len(data) and not data[pos : pos + 1].isspace():
            pos += 1
        if start == pos:
            raise ValueError("truncated PPM header")
        tokens.append(data[start:pos])
    if tokens[0] != b"P6" or tokens[3] != b"255":
        raise ValueError("not a 8-bit binary PPM")
    width, height = int(tokens[1]), int(tokens[2])
    pixels = data[pos + 1 :]
    if width <= 0 or height <= 0 or len(pixels) < width * height * 3:
        raise ValueError("PPM pixels are shorter than its header says")
    return width, height, pixels[: width * height * 3]


def analyse(width: int, height: int, pixels: bytes, grid: int = 64) -> Frame:
    """Sample a ``grid`` x ``grid`` lattice of the picture and describe it."""
    seen: set[tuple[int, int, int]] = set()
    dark = 0
    fingerprint = bytearray()
    total = 0
    for gy in range(grid):
        y = min(height - 1, gy * height // grid)
        for gx in range(grid):
            x = min(width - 1, gx * width // grid)
            i = (y * width + x) * 3
            r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
            # Fewer bits per channel: a smooth gradient is not "many colours".
            seen.add((r >> 3, g >> 3, b >> 3))
            if max(r, g, b) < 24:
                dark += 1
            fingerprint += bytes((r >> 4, g >> 4, b >> 4))
            total += 1
    return Frame(width, height, len(seen), 1 - dark / total, bytes(fingerprint))


def alike(a: Frame, b: Frame) -> bool:
    """True when two frames are nearly the same picture."""
    if len(a.sample) != len(b.sample) or not a.sample:
        return False
    different = sum(1 for i in range(0, len(a.sample), 3) if a.sample[i : i + 3] != b.sample[i : i + 3])
    return different / (len(a.sample) // 3) <= SAME_FRAME


def png(width: int, height: int, pixels: bytes) -> bytes:
    """An RGB PNG, written without any library."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    rows = b"".join(b"\x00" + pixels[y * width * 3 : (y + 1) * width * 3] for y in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 6))
        + chunk(b"IEND", b"")
    )


@dataclass
class Verdict:
    passed: bool
    reasons: list[str] = field(default_factory=list)


def judge(
    frames: list[Frame],
    resets: int,
    max_resets: int,
    qemu_alive: bool,
    serial: str,
    forbid: tuple[str, ...],
    expect: tuple[str, ...],
) -> Verdict:
    """Decide from what was seen. No I/O here, so it is tested on its own."""
    reasons: list[str] = []
    if not qemu_alive:
        reasons.append("QEMU stopped before the end of the check")
    if resets > max_resets:
        reasons.append(f"the machine was reset {resets} times (allowed {max_resets}): a boot loop")
    for pattern in forbid:
        hit = re.search(pattern, serial)
        if hit:
            reasons.append(f"the serial line has {hit.group(0)!r}")
    for pattern in expect:
        if not re.search(pattern, serial):
            reasons.append(f"the serial line never had {pattern!r}")
    last = frames[-STABLE_FRAMES:]
    if len(last) < STABLE_FRAMES:
        reasons.append(f"only {len(frames)} screenshots, need {STABLE_FRAMES}")
    elif not all(f.rich for f in last):
        f = last[-1]
        reasons.append(
            f"the screen is not a desktop: {f.colours} colours, {f.not_black:.0%} not black "
            f"(need {RICH_COLOURS} and {RICH_NOT_BLACK:.0%})"
        )
    elif not all(alike(last[0], f) for f in last[1:]):
        reasons.append("the screen was still changing at the end")
    return Verdict(not reasons, reasons)


class Qmp:
    """The little of QMP this check needs, over a unix socket."""

    def __init__(self, path: str, timeout: float = 60.0) -> None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.sock = socket.socket(socket.AF_UNIX)
                self.sock.connect(path)
                break
            except OSError:
                self.sock.close()
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.2)
        self.sock.settimeout(30)
        self.buf = b""
        self.events: list[str] = []
        self._read()  # the greeting
        self.execute("qmp_capabilities")

    def _read(self) -> dict:
        while b"\n" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("QMP socket closed")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line)

    def execute(self, command: str, **arguments: object) -> dict:
        message = {"execute": command}
        if arguments:
            message["arguments"] = arguments
        self.sock.sendall(json.dumps(message).encode() + b"\n")
        while True:
            reply = self._read()
            if "event" in reply:
                self.events.append(reply["event"])
                continue
            if "error" in reply:
                raise RuntimeError(f"{command}: {reply['error'].get('desc', reply['error'])}")
            return reply

    def count(self, event: str) -> int:
        return self.events.count(event)

    def close(self) -> None:
        self.sock.close()


def find_ovmf(explicit: str | None) -> str:
    if explicit:
        return explicit
    for path in OVMF_CANDIDATES:
        if os.path.exists(path):
            return path
    raise SystemExit("qemu_smoke: no UEFI firmware found; pass --ovmf PATH")


def qemu_command(iso: str, ovmf: str, memory: str, qmp: str, serial: str, kvm: bool) -> list[str]:
    command = [
        "qemu-system-x86_64",
        "-machine", "q35" + (",accel=kvm" if kvm else ""),
        "-m", memory,
        "-smp", "4",
        "-bios", ovmf,
        "-cdrom", iso,
        "-boot", "d",
        "-vga", "virtio",
        "-display", "none",
        "-serial", f"file:{serial}",
        "-qmp", f"unix:{qmp},server=on,wait=off",
        "-nic", "user,model=virtio-net-pci",
    ]
    if kvm:
        command += ["-cpu", "host"]
    else:
        command += ["-cpu", "max"]
    return command


def run(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    iso = os.fspath(args.iso)
    if not os.path.isfile(iso):
        print(f"qemu_smoke: no such file: {iso}", file=sys.stderr)
        return 2
    if shutil.which("qemu-system-x86_64") is None:
        print("qemu_smoke: qemu-system-x86_64 is not installed", file=sys.stderr)
        return 2
    ovmf = find_ovmf(args.ovmf)
    kvm = os.access("/dev/kvm", os.R_OK | os.W_OK) and not args.no_kvm
    serial_path = out / "serial.log"
    serial_path.write_bytes(b"")
    tmp = tempfile.mkdtemp(prefix="vilna-smoke-")
    qmp_path = os.path.join(tmp, "qmp.sock")
    # No -no-reboot: QEMU would exit on the first reset and hide a boot loop
    # behind "QEMU stopped"; the verdict counts the resets instead.
    command = qemu_command(iso, ovmf, args.memory, qmp_path, str(serial_path), kvm)
    forbid = tuple(args.forbid) if args.forbid else DEFAULT_FORBID
    expect = tuple(args.expect or ())
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    frames: list[Frame] = []
    last_pixels: tuple[int, int, bytes] | None = None
    started = time.monotonic()
    qemu_alive = True
    qmp: Qmp | None = None
    try:
        qmp = Qmp(qmp_path)
        shot = os.path.join(tmp, "screen.ppm")
        while time.monotonic() - started < args.timeout:
            time.sleep(args.interval)
            if process.poll() is not None:
                qemu_alive = False
                break
            try:
                qmp.execute("screendump", filename=shot)
                width, height, pixels = parse_ppm(Path(shot).read_bytes())
            except (RuntimeError, ValueError, OSError):
                continue  # no display output yet
            last_pixels = (width, height, pixels)
            frames.append(analyse(width, height, pixels))
            if time.monotonic() - started >= args.settle and len(frames) >= STABLE_FRAMES:
                now = serial_path.read_text(errors="replace")
                if judge(frames, qmp.count("RESET"), args.max_resets, True, now, forbid, expect).passed:
                    break  # a stable desktop: no need to wait for the timeout
    finally:
        resets = qmp.count("RESET") if qmp else 0
        if qmp:
            try:
                qmp.close()
            except OSError:
                pass
        stderr = b""
        if process.poll() is None:
            process.terminate()
            try:
                _, stderr = process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                _, stderr = process.communicate()
        elif process.stderr:
            stderr = process.stderr.read()
        if not frames and stderr:  # QEMU did not even start: say why
            print(stderr.decode(errors="replace")[-2000:], file=sys.stderr)
        shutil.rmtree(tmp, ignore_errors=True)
    serial = serial_path.read_text(errors="replace")
    verdict = judge(
        frames,
        resets,
        args.max_resets,
        qemu_alive,
        serial,
        forbid,
        expect,
    )
    if last_pixels:
        (out / "last.png").write_bytes(png(*last_pixels))
    report = {
        "iso": os.path.basename(iso),
        "kvm": kvm,
        "seconds": round(time.monotonic() - started),
        "screenshots": len(frames),
        "resets": resets,
        "passed": verdict.passed,
        "reasons": verdict.reasons,
        "last_frame": {k: v for k, v in asdict(frames[-1]).items() if k != "sample"} if frames else None,
        "qemu_stderr": stderr.decode(errors="replace")[-2000:],
    }
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(("PASS" if verdict.passed else "FAIL") + ": " + ("; ".join(verdict.reasons) or "the screen shows a stable desktop"))
    return 0 if verdict.passed else 1


def self_check() -> int:
    """The verdict on made-up frames, so CI can run it without QEMU."""
    desktop = Frame(1280, 800, 200, 0.9, bytes(range(256)) * 12)
    black = Frame(1280, 800, 1, 0.0, bytes(3 * 64 * 64))
    cases = [
        (judge([desktop] * 5, 0, 1, True, "", (), ()).passed, True),
        (judge([black] * 5, 0, 1, True, "", (), ()).passed, False),
        (judge([desktop] * 5, 3, 1, True, "", (), ()).passed, False),
        (judge([desktop] * 5, 0, 1, True, "Kernel panic", DEFAULT_FORBID, ()).passed, False),
    ]
    bad = [i for i, (got, want) in enumerate(cases) if got != want]
    print("self-check " + ("ok" if not bad else f"failed: {bad}"))
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("iso", nargs="?", help="the Vilna-Live ISO")
    parser.add_argument("--out", default="smoke-out", help="folder for report.json, last.png, serial.log")
    parser.add_argument("--memory", default="8G", help="guest RAM (default 8G, the stated minimum)")
    parser.add_argument("--timeout", type=int, default=600, help="seconds to wait for a desktop")
    parser.add_argument("--settle", type=int, default=90, help="earliest second a PASS may be called")
    parser.add_argument("--interval", type=int, default=10, help="seconds between screenshots")
    parser.add_argument("--max-resets", type=int, default=1)
    parser.add_argument("--ovmf", help="UEFI firmware file (default: looked up)")
    parser.add_argument("--no-kvm", action="store_true", help="do not use KVM even if present")
    parser.add_argument("--forbid", action="append", help="regex that must not appear on the serial line")
    parser.add_argument("--expect", action="append", help="regex that must appear on the serial line")
    parser.add_argument("--self-check", action="store_true")
    args = parser.parse_args(argv)
    if args.self_check:
        return self_check()
    if not args.iso:
        parser.error("give the ISO, or --self-check")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
