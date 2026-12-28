#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The health-checker plugin that may roll an update back.

It runs with fake systemctl and systemd-bless-boot, so nothing here
needs a system to break.
"""

import os
import pathlib
import subprocess
import tempfile
import unittest

PLUGIN = (pathlib.Path(__file__).resolve().parent.parent
          / "obs/packages/vilna-branding/vilna-health-login-screen.sh")

SYSTEMCTL = r"""#!/bin/bash
case "$1" in
get-default) echo "$FAKE_DEFAULT" ;;
list-units) for u in $FAKE_FAILED; do echo "$u loaded failed failed x"; done ;;
show)
    case "$3 $5" in
    "ActiveState dbus.service") echo "$FAKE_BUS" ;;
    "ActiveState display-manager.service") echo "$FAKE_DM" ;;
    "NRestarts display-manager.service")
        # A crash loop: one more restart each time it is asked.
        if [ -n "$FAKE_LOOP" ]; then echo >>"$FAKE_LOOP"; wc -l <"$FAKE_LOOP"; else echo 0; fi ;;
    esac ;;
esac
"""


class Plugin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        for name, body in {
            "systemctl": SYSTEMCTL,
            "bless": "#!/bin/sh\necho $FAKE_STATUS\n",
            "logger": '#!/bin/sh\necho "$@" >>"$FAKE_LOG"\n',
        }.items():
            (self.dir / name).write_text(body)
            (self.dir / name).chmod(0o755)

    def check(self, dm="active", status="indeterminate", cmdline="quiet",
              default="graphical.target", failed="", bus="active", loop=False):
        (self.dir / "cmdline").write_text(cmdline + "\n")
        env = dict(
            os.environ,
            PATH=f"{self.dir}:{os.environ['PATH']}",
            VILNA_BLESS_BOOT=str(self.dir / "bless"),
            VILNA_CMDLINE=str(self.dir / "cmdline"),
            VILNA_HEALTH_WAIT="1", VILNA_HEALTH_SETTLE="0", VILNA_HEALTH_STEP="1",
            FAKE_DM=dm, FAKE_STATUS=status, FAKE_DEFAULT=default,
            FAKE_FAILED=failed, FAKE_BUS=bus,
            FAKE_LOOP=str(self.dir / "restarts") if loop else "",
            FAKE_LOG=str(self.dir / "log"),
        )
        return subprocess.run(["bash", str(PLUGIN), "check"], env=env, timeout=30).returncode

    def log(self):
        path = self.dir / "log"
        return path.read_text() if path.exists() else ""

    def test_offline_and_gloxi_down_do_not_fail_an_update(self):
        failed = "NetworkManager.service systemd-resolved.service gloxi.service sandrod.service"
        self.assertEqual(self.check(failed=failed), 0)
        self.assertIn("gloxi.service", self.log())

    def test_a_login_screen_that_is_broken_fails_a_new_snapshot(self):
        for case in (dict(dm="failed"), dict(dm="activating"), dict(dm="inactive"),
                     dict(loop=True), dict(bus="failed")):
            for status in ("indeterminate", "dirty"):
                with self.subTest(status=status, **case):
                    self.assertEqual(self.check(status=status, **case), 1)

    def test_a_question_systemd_does_not_answer_is_not_a_failure(self):
        self.assertEqual(self.check(dm="", bus=""), 0)

    def test_a_state_that_booted_before_is_never_failed(self):
        for status in ("clean", "good", ""):
            with self.subTest(status=status):
                self.assertEqual(self.check(dm="failed", status=status), 0)

    def test_text_mode_has_no_login_screen_to_check(self):
        for case in (dict(default="multi-user.target"),
                     dict(cmdline="quiet systemd.unit=multi-user.target"),
                     dict(cmdline="quiet 3")):
            with self.subTest(**case):
                self.assertEqual(self.check(dm="inactive", **case), 0)
        self.assertEqual(self.check(dm="failed", cmdline="console=ttyS0,115200 quiet"), 1)


if __name__ == "__main__":
    unittest.main()
