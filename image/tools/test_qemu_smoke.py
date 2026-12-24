#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for image/tools/qemu_smoke.py: the verdict logic and QMP, with no QEMU.

Run: python3 image/tools/test_qemu_smoke.py
"""

import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import qemu_smoke as q  # after sys.path.insert above


def ppm(width, height, pixel):
    return b"P6\n%d %d\n255\n" % (width, height) + b"".join(pixel(x, y) for y in range(height) for x in range(width))


def desktop(x, y):
    return bytes(((x * 7) % 256, (y * 5) % 256, ((x + y) * 3) % 256))


def black(x, y):
    return b"\x00\x00\x00"


def frame_of(pixel):
    w, h, px = q.parse_ppm(ppm(128, 96, pixel))
    return q.analyse(w, h, px, grid=32)


class Frames(unittest.TestCase):
    def test_a_busy_picture_is_rich_and_a_black_one_is_not(self):
        self.assertTrue(frame_of(desktop).rich)
        self.assertFalse(frame_of(black).rich)

    def test_a_ppm_cut_short_is_refused(self):
        with self.assertRaises(ValueError):
            q.parse_ppm(ppm(8, 8, black)[:-5])

    def test_alike_tells_a_changed_picture_from_the_same_one(self):
        self.assertTrue(q.alike(frame_of(desktop), frame_of(desktop)))
        self.assertFalse(q.alike(frame_of(desktop), frame_of(black)))

    def test_png_decodes_to_the_same_pixels(self):
        data = q.png(2, 1, b"\x01\x02\x03\x04\x05\x06")
        idat = data.index(b"IDAT")
        size = int.from_bytes(data[idat - 4 : idat], "big")
        raw = zlib.decompress(data[idat + 4 : idat + 4 + size])
        self.assertEqual(raw, b"\x00\x01\x02\x03\x04\x05\x06")


class Verdict(unittest.TestCase):
    def judge(self, frames, **kw):
        base = dict(resets=0, max_resets=1, qemu_alive=True, serial="", forbid=q.DEFAULT_FORBID, expect=())
        base.update(kw)
        return q.judge(frames, **base)

    def test_a_stable_desktop_passes(self):
        self.assertTrue(self.judge([frame_of(desktop)] * 4).passed)

    def test_a_black_screen_fails_even_if_nothing_else_is_wrong(self):
        v = self.judge([frame_of(black)] * 4)
        self.assertFalse(v.passed)
        self.assertIn("not a desktop", v.reasons[0])

    def test_too_few_screenshots_do_not_pass(self):
        self.assertFalse(self.judge([frame_of(desktop)]).passed)

    def test_a_boot_loop_fails_despite_a_good_last_screen(self):
        self.assertFalse(self.judge([frame_of(desktop)] * 4, resets=5).passed)

    def test_a_panic_on_the_serial_line_fails(self):
        v = self.judge([frame_of(desktop)] * 4, serial="[ 3.1] Kernel panic - not syncing")
        self.assertFalse(v.passed)

    def test_an_expected_line_that_never_came_fails(self):
        self.assertFalse(self.judge([frame_of(desktop)] * 4, expect=("Reached target Graphical",)).passed)

    def test_a_screen_still_changing_fails(self):
        other = frame_of(lambda x, y: desktop(y, x + 40))
        self.assertFalse(self.judge([frame_of(desktop), other, frame_of(desktop), other]).passed)


class QmpTalk(unittest.TestCase):
    def test_events_between_a_command_and_its_reply_are_counted(self):
        path = os.path.join(tempfile.mkdtemp(), "qmp.sock")
        server = socket.socket(socket.AF_UNIX)
        server.bind(path)
        server.listen(1)

        def serve():
            conn, _ = server.accept()
            f = conn.makefile("rwb")
            f.write(b'{"QMP": {"version": {}}}\n')
            f.flush()
            for _ in range(2):
                line = json.loads(f.readline())
                if line["execute"] == "screendump":
                    f.write(b'{"event": "RESET"}\n')
                f.write(b'{"return": {}}\n')
                f.flush()
            conn.close()

        thread = threading.Thread(target=serve)
        thread.start()
        qmp = q.Qmp(path, timeout=5)
        qmp.execute("screendump", filename="x")
        self.assertEqual(qmp.count("RESET"), 1)
        qmp.close()
        thread.join()
        server.close()


if __name__ == "__main__":
    unittest.main()
