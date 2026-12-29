# SPDX-License-Identifier: GPL-3.0-or-later
"""The recovery key step of the installer (#880): skip, repeat, interruption, and
where the key must never stay (D313).

The step lives on the Sandro screen (``confirm.py``, ``confirm_window.py``), which
hands the key to the installer through one JSON line and the installer's
``Vault``; the key is written to a USB stick by ``keysave.write``; the engine
(``engine.py``, ``encryption.run_steps``) enrolls it through standard input only.

No disk, root, LUKS or network is used: the engine runs against the fake
system of ``test_engine.py``, and the stick is a directory under ``tmp_path``.
Every key is made at run time by ``encryption.recovery_key()``, so no key-like
string is written in this file. The GTK window itself is not opened here (the
window tests need GTK 4 and a display); its decisions are tested through the
GTK-free functions it calls.

Tests marked xfail(strict=True) pin confirmed defects on unmodified main
without weakening the assertion.
"""

from __future__ import annotations

import builtins
import errno
import json
import logging
import os
import stat
import subprocess
import traceback
from pathlib import Path

import pytest
from test_confirm import full_plan
from test_engine import KEY, FakeSystem
from test_engine import setup as engine_setup  # noqa: F401  (fixture)
from vilna_mcp_installer import machine as machines
from vilna_mcp_installer import plan as plans

from vilna_installer import confirm, encryption, keysave
from vilna_installer import engine as eng
from vilna_installer.vault import Vault

HEADING = "Vilna disk recovery key (test heading):"


# --- helpers ---------------------------------------------------------------------


def bare(key: str) -> str:
    """The key without its dashes, as a program might echo it."""
    return encryption.normalize(key)


def holds_key(data: bytes, key: str) -> bool:
    """True when ``data`` contains the key, with or without dashes, in any case."""
    text = data.decode("utf-8", "replace").lower()
    return key.lower() in text or bare(key) in encryption.normalize(text)


def tree_hits(root: Path, key: str) -> list[str]:
    """Every file under ``root`` (symlinks not followed) that holds the key."""
    hits = []
    for folder, _dirs, files in os.walk(root):
        for name in files:
            path = Path(folder) / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                if holds_key(path.read_bytes(), key):
                    hits.append(str(path.relative_to(root)))
            except OSError:
                continue
    return hits


def chain_text(exc: BaseException) -> str:
    """The exception, its causes and contexts, and the formatted traceback."""
    parts = ["".join(traceback.format_exception(exc))]
    seen = set()
    todo: list[BaseException | None] = [exc]
    while todo:
        e = todo.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        parts += [str(e), repr(e), repr(getattr(e, "args", ()))]
        todo += [e.__cause__, e.__context__]
    return "\n".join(parts)


class EnvGuard(dict):
    """A copy of the environment that records every write."""

    def __init__(self, base):
        super().__init__(base)
        self.writes: list[tuple[str, str]] = []

    def __setitem__(self, k, v):
        self.writes.append((str(k), str(v)))
        super().__setitem__(k, v)


@pytest.fixture
def umask_zero():
    old = os.umask(0)
    try:
        yield
    finally:
        os.umask(old)


@pytest.fixture
def screen_plan(tmp_path):
    path = tmp_path / "screen" / "plan.json"
    path.parent.mkdir()
    full_plan(path)
    return path


def stick(tmp_path: Path) -> Path:
    folder = tmp_path / "stick"
    folder.mkdir()
    return folder


class FailingOpen:
    """Wraps the file of ``open(path, "xb")`` and fails while writing it."""

    def __init__(self, f, how: str):
        self.f, self.how = f, how

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.f.close()
        return False

    def write(self, data):
        if self.how == "short":
            return self.f.write(data[: len(data) // 2])
        self.f.write(data[:24])
        self.f.flush()
        if self.how == "enospc":
            raise OSError(errno.ENOSPC, "No space left on device")
        if self.how == "eio":
            raise OSError(errno.EIO, "Input/output error")
        if self.how == "interrupt":
            raise KeyboardInterrupt
        raise AssertionError(self.how)

    def flush(self):
        self.f.flush()

    def fileno(self):
        return self.f.fileno()


@pytest.fixture
def failing_stick_write(monkeypatch):
    def set_failure(how: str):
        real_open = builtins.open

        def fake_open(path, mode="r", *a, **k):
            f = real_open(path, mode, *a, **k)
            if mode == "xb":
                return FailingOpen(f, how)
            return f

        monkeypatch.setattr(builtins, "open", fake_open)

    return set_failure


class RecordingSystem(FakeSystem):
    """The fake system of test_engine, with a failure at one command.

    ``fail_at`` is a substring of the command line. ``mode``: ``echo`` (exit 1
    and the standard input written to stderr), ``plain`` (exit 1), or an
    exception raised by the call.
    """

    def __init__(self, root, fail_at=None, mode="plain"):
        super().__init__(root)
        self.fail_at = fail_at
        self.mode = mode
        self.envs: list[dict | None] = []

    def __call__(self, argv, input=None, text=False, **kw):
        self.envs.append(kw.get("env"))
        if self.fail_at and self.fail_at in " ".join(argv):
            self.calls.append((list(argv), input, kw.get("cwd")))
            if isinstance(self.mode, BaseException):
                raise self.mode
            if self.mode == "echo":
                msg = b"refused: " + (input or b"")
                return subprocess.CompletedProcess(argv, 1, b"", msg)
            return subprocess.CompletedProcess(argv, 1, b"", b"failed")
        return super().__call__(argv, input=input, text=text, **kw)


def engine_for(setup, fail=None, mode="plain", secrets=None):
    from test_engine import make

    engine, _system, progress, lines = make(setup, secrets)
    fake = RecordingSystem(engine.work / "root", fail_at=fail, mode=mode)
    engine.run = fake
    return engine, fake, progress, lines


def run_engine(engine):
    try:
        engine.install()
    except BaseException as e:  # noqa: BLE001  (KeyboardInterrupt too)
        return e
    return None


KEYCTL_RECOVERY = "padd user sdbootutil"
CREDS_RECOVERY = "sdbootutil-enroll.recovery-pin"


# --- 1. skip: leaving the step without confirming ------------------------------------


def test_going_back_does_not_confirm_and_changes_nothing_on_disk(screen_plan, tmp_path):
    before = screen_plan.read_bytes()
    key = encryption.recovery_key()
    back = confirm.parse(confirm.answer(confirm.Outcome(False, recovery_key=key)))
    assert back == confirm.Outcome(False, recovery_key=key)
    assert screen_plan.read_bytes() == before
    plan = plans.load(screen_plan)
    assert plan["confirmed_by_user"] is False
    assert not plan["disk"]["encryption"].get("recovery_key_acknowledged")
    assert tree_hits(tmp_path, key) == []


@pytest.mark.parametrize(
    "stdout",
    ["", "Gtk-WARNING **: cannot open display\n", "Traceback (most recent call last):\n", "[]"],
)
def test_a_screen_closed_or_crashed_is_back_without_a_key(stdout, screen_plan):
    outcome = confirm.parse(stdout)
    assert outcome == confirm.Outcome(False)
    assert outcome.recovery_key is None
    assert plans.load(screen_plan)["confirmed_by_user"] is False


def test_the_step_cannot_be_skipped_while_the_disk_is_encrypted(screen_plan):
    machine = machines.DemoMachine("windows")
    seen = confirm.check(screen_plan, machine, confirm.texts_for(plans.load(screen_plan))).plan
    with pytest.raises(confirm.NotConfirmed, match="recovery key"):
        confirm.confirm(screen_plan, machine, seen=seen, key_typed_back=False)
    plan = plans.load(screen_plan)
    assert plan["confirmed_by_user"] is False
    assert not plan["disk"]["encryption"].get("recovery_key_acknowledged")


def test_without_encryption_no_key_is_needed_or_returned(tmp_path):
    path = tmp_path / "plan.json"
    full_plan(path, "empty", method="none")
    machine = machines.DemoMachine("empty")
    checked = confirm.check(path, machine, confirm.texts_for(plans.load(path)))
    assert not confirm.encrypted(checked.plan)
    confirm.confirm(path, machine, seen=checked.plan, key_typed_back=False)
    assert plans.load(path)["confirmed_by_user"] is True
    # The window returns the key only for an encrypted plan (confirm_window._go_back).
    assert json.loads(confirm.answer(confirm.Outcome(False))) == {"answer": "back"}


def test_the_engine_refuses_an_encrypted_plan_without_the_key_before_writing(engine_setup):  # noqa: F811
    engine, fake, _progress, _lines = engine_for(engine_setup, secrets={"user": "pw"})
    err = run_engine(engine)
    assert isinstance(err, eng.EngineError) and "recovery key" in str(err)
    assert not err.touched
    assert not any(a[0] in ("systemd-repart", "losetup", "keyctl") for a in fake.argvs())
    assert not (engine.work / "keys").exists()


def test_a_screen_that_did_not_answer_leaves_the_vault_without_a_key(screen_plan):
    vault = Vault()
    # Nothing confirmed and no answer: the installer puts no key into the vault.
    outcome = confirm.parse("")
    if outcome.recovery_key:
        vault.put("recovery_key", outcome.recovery_key)
    assert not vault.has("recovery_key")
    assert "recovery_key" not in screen_plan.read_text()


# --- 2. repeat: back and forth, repeated confirmation, repeated save -----------------


def test_going_back_and_returning_keeps_the_same_key():
    vault = Vault()
    key = encryption.recovery_key()
    # First visit: back, the screen returns its key, the installer keeps it.
    first = confirm.parse(confirm.answer(confirm.Outcome(False, recovery_key=key)))
    vault.put("recovery_key", first.recovery_key)
    # Second visit: the installer gives the same key on the screen's standard input.
    given = vault.peek("recovery_key")
    assert given == key
    again = confirm.parse(confirm.answer(confirm.Outcome(False, recovery_key=given)))
    vault.put("recovery_key", again.recovery_key)
    assert vault.peek("recovery_key") == key
    done = confirm.parse(confirm.answer(confirm.Outcome(True, "a" * 64, key)))
    assert done.confirmed and done.recovery_key == key


def test_a_new_key_replaces_the_old_one_in_the_vault():
    vault = Vault()
    old, new = encryption.recovery_key(), encryption.recovery_key()
    vault.put("recovery_key", old)
    vault.put("recovery_key", new)
    assert vault.peek("recovery_key") == new
    assert vault.take("recovery_key") == new
    assert vault.take("recovery_key") is None
    assert old not in repr(vault) and new not in repr(vault)


def test_forgetting_the_key_removes_it_from_the_vault():
    vault = Vault()
    vault.put("recovery_key", encryption.recovery_key())
    vault.forget("recovery_key")
    assert not vault.has("recovery_key") and vault.peek("recovery_key") is None


def test_confirming_twice_is_idempotent(screen_plan):
    machine = machines.DemoMachine("windows")
    seen = confirm.check(screen_plan, machine, confirm.texts_for(plans.load(screen_plan))).plan
    one = confirm.confirm(screen_plan, machine, seen=seen, key_typed_back=True)
    two = confirm.confirm(screen_plan, machine, seen=seen, key_typed_back=True)
    assert one == two == confirm.sha256(screen_plan)
    plan = plans.load(screen_plan)
    assert plan["confirmed_by_user"] is True
    assert plan["disk"]["encryption"]["recovery_key_acknowledged"] is True


def test_the_answer_round_trip_is_stable_when_repeated():
    key = encryption.recovery_key()
    line = confirm.answer(confirm.Outcome(True, "b" * 64, key))
    for _ in range(3):
        assert confirm.parse(line) == confirm.Outcome(True, "b" * 64, key)
        line = confirm.answer(confirm.parse(line))


@pytest.mark.parametrize("bad", ["", "abc", "1" * 71, "Z" * 8, "a" * 64, "../" + "c" * 60])
def test_a_malformed_key_in_the_answer_is_never_taken(bad):
    text = json.dumps({"answer": "confirmed", "plan_sha256": "c" * 64, "recovery_key": bad})
    assert confirm.parse(text) == confirm.Outcome(False)
    back = json.dumps({"answer": "back", "recovery_key": bad})
    assert confirm.parse(back).recovery_key is None


@pytest.mark.parametrize("bad", [5, ["c"], {"k": "c"}, True])
def test_a_key_of_the_wrong_type_in_the_answer_is_never_taken(bad):
    text = json.dumps({"answer": "back", "recovery_key": bad})
    assert confirm.parse(text).recovery_key is None
    text = json.dumps({"answer": "confirmed", "plan_sha256": "c" * 64, "recovery_key": bad})
    assert confirm.parse(text) == confirm.Outcome(False)


def test_saving_again_never_overwrites_an_earlier_file(tmp_path):
    folder = stick(tmp_path)
    key = encryption.recovery_key()
    paths = [keysave.write(folder, key, HEADING) for _ in range(3)]
    assert len(set(paths)) == 3
    for p in paths:
        assert key in p.read_text(encoding="utf-8")
    assert sorted(p.name for p in folder.iterdir()) == [
        "vilna-recovery-key-2.txt",
        "vilna-recovery-key-3.txt",
        "vilna-recovery-key.txt",
    ]


def test_the_saved_file_holds_the_heading_and_the_key_with_windows_line_ends(tmp_path):
    folder = stick(tmp_path)
    key = encryption.recovery_key()
    path = keysave.write(folder, key, HEADING)
    assert path.read_bytes() == f"{HEADING}\r\n\r\n{key}\r\n".encode()


def test_too_many_key_files_on_the_stick_is_a_clean_error(tmp_path):
    folder = stick(tmp_path)
    for n in range(1, 100):
        name = "vilna-recovery-key.txt" if n == 1 else f"vilna-recovery-key-{n}.txt"
        (folder / name).write_text("older copy")
    key = encryption.recovery_key()
    with pytest.raises(OSError, match="too many"):
        keysave.write(folder, key, HEADING)
    assert tree_hits(folder, key) == []
    assert all(p.read_text() == "older copy" for p in folder.iterdir())


# --- 3. interruption and failure -----------------------------------------------------


@pytest.mark.parametrize("how", ["enospc", "eio", "short", "interrupt"])
def test_a_failed_save_raises_and_does_not_touch_other_files(tmp_path, failing_stick_write, how):
    folder = stick(tmp_path)
    older = folder / "holiday.txt"
    older.write_text("photos")
    failing_stick_write(how)
    key = encryption.recovery_key()
    with pytest.raises((OSError, KeyboardInterrupt)):
        keysave.write(folder, key, HEADING)
    assert older.read_text() == "photos"


@pytest.mark.parametrize("how", ["enospc", "eio", "short", "interrupt"])
def test_a_failed_save_leaves_no_file_with_the_key(tmp_path, failing_stick_write, how):
    folder = stick(tmp_path)
    failing_stick_write(how)
    key = encryption.recovery_key()
    with pytest.raises((OSError, KeyboardInterrupt)):
        keysave.write(folder, key, HEADING)
    assert tree_hits(folder, key) == []
    assert list(folder.iterdir()) == []


def test_a_read_only_stick_fails_cleanly(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root writes to a read-only folder")
    folder = stick(tmp_path)
    folder.chmod(0o500)
    key = encryption.recovery_key()
    try:
        with pytest.raises(OSError):
            keysave.write(folder, key, HEADING)
    finally:
        folder.chmod(0o700)
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize(
    ("fail", "mode"),
    [
        (KEYCTL_RECOVERY, "plain"),
        (CREDS_RECOVERY, "plain"),
        ("--method=recovery-key", "plain"),
        (KEYCTL_RECOVERY, subprocess.TimeoutExpired(["keyctl"], 1)),
        (CREDS_RECOVERY, subprocess.TimeoutExpired(["chroot"], 1)),
        (KEYCTL_RECOVERY, OSError(errno.EIO, "Input/output error")),
    ],
)
def test_a_failed_enrollment_reports_without_the_key_and_wipes_the_key_file(
    engine_setup,  # noqa: F811
    fail,
    mode,
):
    engine, fake, progress, lines = engine_for(engine_setup, fail=fail, mode=mode)
    err = run_engine(engine)
    assert isinstance(err, eng.EngineError)
    assert not holds_key(chain_text(err).encode(), KEY)
    assert not holds_key(progress.path.read_text().encode(), KEY)
    assert not any(holds_key(line.encode(), KEY) for line in lines)
    assert eng.read_progress(progress.path)["state"] == "failed"
    keys = engine.work / "keys"
    assert not keys.exists() or list(keys.iterdir()) == []
    assert tree_hits(engine.work, KEY) == []
    for name in encryption.KEYRING_ENTRIES:
        assert any(a[:4] == ["keyctl", "purge", "user", name] for a in fake.argvs())


@pytest.mark.parametrize("fail", [KEYCTL_RECOVERY, CREDS_RECOVERY, "--method=recovery-key"])
def test_an_interrupt_during_enrollment_wipes_the_key_file_and_the_keyring(
    engine_setup,  # noqa: F811
    fail,
):
    engine, fake, progress, _lines = engine_for(engine_setup, fail=fail, mode=KeyboardInterrupt())
    err = run_engine(engine)
    assert isinstance(err, KeyboardInterrupt)
    keys = engine.work / "keys"
    assert not keys.exists() or list(keys.iterdir()) == []
    assert tree_hits(engine.work, KEY) == []
    assert not holds_key(progress.path.read_text().encode(), KEY)
    for name in encryption.KEYRING_ENTRIES:
        assert any(a[:4] == ["keyctl", "purge", "user", name] for a in fake.argvs())


def test_a_successful_install_leaves_no_key_on_disk_and_forgets_the_keyring(engine_setup):  # noqa: F811
    engine, _fake, progress, _lines = engine_for(engine_setup)
    assert run_engine(engine) is None
    assert eng.read_progress(progress.path)["state"] == "done"
    keys = engine.work / "keys"
    assert not keys.exists() or list(keys.iterdir()) == []
    assert tree_hits(engine.work, KEY) == []
    assert tree_hits(progress.path.parent, KEY) == []


def test_a_retry_after_a_failure_enrolls_the_key_once_more_and_leaves_nothing(engine_setup):  # noqa: F811
    engine, _fake, _progress, _lines = engine_for(engine_setup, fail=KEYCTL_RECOVERY, mode="plain")
    assert isinstance(run_engine(engine), eng.EngineError)
    again, fake2, _progress2, _lines2 = engine_for(engine_setup)
    again.work = again.work / "retry"
    again.root = again.work / "root"
    fake2.root = again.root
    assert run_engine(again) is None
    enrolled = [a for a in fake2.argvs() if "--method=recovery-key" in a]
    assert len(enrolled) == 1
    assert tree_hits(again.work, KEY) == []
    keys = again.work / "keys"
    assert not keys.exists() or list(keys.iterdir()) == []


# --- 4. the key never stays in logs, output, argv, env, errors or temp files ----------


def test_a_successful_install_keeps_the_key_out_of_logs_argv_env_and_output(
    engine_setup,  # noqa: F811
    capsys,
    caplog,
    monkeypatch,
):
    caplog.set_level(logging.DEBUG)
    guard = EnvGuard(os.environ)
    monkeypatch.setattr(os, "environ", guard)
    engine, fake, progress, lines = engine_for(engine_setup)
    assert run_engine(engine) is None
    out = capsys.readouterr()
    assert not holds_key((out.out + out.err).encode(), KEY)
    assert not holds_key(caplog.text.encode(), KEY)
    assert not any(holds_key(line.encode(), KEY) for line in lines)
    assert not holds_key(progress.path.read_text().encode(), KEY)
    for argv, _given, _cwd in fake.calls:
        assert not holds_key(" ".join(argv).encode(), KEY)
    for env in fake.envs:
        if env:
            assert not holds_key(" ".join(f"{k}={v}" for k, v in env.items()).encode(), KEY)
    assert not any(holds_key(f"{k}={v}".encode(), KEY) for k, v in guard.writes)
    assert not any(holds_key(v.encode(), KEY) for v in os.environ.values())
    # The key did reach the programs that enroll it, on standard input.
    given = [g for _a, g, _c in fake.calls if g]
    assert any(holds_key(g if isinstance(g, bytes) else g.encode(), KEY) for g in given)
    assert tree_hits(progress.path.parent, KEY) == []


def test_the_recovery_key_steps_name_the_secret_and_never_carry_it(tmp_path):
    key_file = tmp_path / "k"
    for method in ("tpm2", "tpm2-pin", "passphrase"):
        todo = encryption.steps(
            method,
            crypt_part="/dev/vda2",
            crypt_uuid="0b0e8c5a-1111-4222-8333-944455556666",
            root_uuid="7c7c7c7c-1111-4222-8333-944455556666",
            root=str(tmp_path),
            key_file=key_file,
        )
        carriers = [s for s in todo if s.stdin == "recovery_key"]
        assert carriers, method
        for step in todo:
            assert KEY not in step.shown()
            assert all(KEY not in a for a in step.argv)
            assert step.stdin_text is None or KEY not in step.stdin_text
            assert step.text is None or KEY not in step.text


def test_the_screen_command_line_never_carries_the_key(tmp_path):
    argv = confirm.command(tmp_path / "plan.json", demo="windows", window=True)
    assert not any(encryption.RECOVERY_RE.search(a) for a in argv)
    assert not any("recovery" in a for a in argv)


def test_the_request_to_the_engine_hides_the_key_in_its_repr():
    vault = Vault()
    vault.put("recovery_key", KEY)
    line = eng.request_line(Path("/run/plan.json"), "a" * 64, vault, 1000)
    request = eng.Request.parse(line)
    assert request.secrets["recovery_key"] == KEY
    assert not holds_key(repr(request).encode(), KEY)
    assert not vault.has("recovery_key")


@pytest.mark.parametrize(
    "line",
    [
        '{"plan": "/p", "plan_sha256": "' + "a" * 64 + '", "secrets": {"recovery_key": "' + KEY,
        json.dumps({"plan": "/p", "plan_sha256": "a" * 64, "secrets": {"recovery_key": [KEY]}}),
        json.dumps({"plan": "/p", "plan_sha256": "a" * 64, "secrets": KEY}),
        json.dumps({"plan": "rel", "plan_sha256": "a" * 64, "secrets": {"recovery_key": KEY}}),
        json.dumps({"plan": "/p", "plan_sha256": "nope", "secrets": {"recovery_key": KEY}}),
    ],
)
def test_a_bad_request_is_refused_without_the_key_in_the_error(line):
    with pytest.raises(eng.EngineError) as info:
        eng.Request.parse(line)
    assert not holds_key(chain_text(info.value).encode(), KEY)


@pytest.mark.parametrize("fail", [KEYCTL_RECOVERY, CREDS_RECOVERY])
def test_a_program_that_echoes_the_key_does_not_leak_it_into_errors_or_logs(
    engine_setup,  # noqa: F811
    fail,
    capsys,
    caplog,
):
    caplog.set_level(logging.DEBUG)
    engine, _fake, progress, lines = engine_for(engine_setup, fail=fail, mode="echo")
    err = run_engine(engine)
    assert isinstance(err, eng.EngineError)
    out = capsys.readouterr()
    assert not holds_key(chain_text(err).encode(), KEY)
    assert not any(holds_key(line.encode(), KEY) for line in lines)
    assert not holds_key(progress.path.read_text().encode(), KEY)
    assert not holds_key((out.out + out.err + caplog.text).encode(), KEY)


@pytest.mark.parametrize("fail", [KEYCTL_RECOVERY, CREDS_RECOVERY])
def test_a_program_that_echoes_the_key_still_cleans_up_its_files(engine_setup, fail):  # noqa: F811
    engine, _fake, _progress, _lines = engine_for(engine_setup, fail=fail, mode="echo")
    assert isinstance(run_engine(engine), eng.EngineError)
    assert tree_hits(engine.work, KEY) == []
    keys = engine.work / "keys"
    assert not keys.exists() or list(keys.iterdir()) == []


def test_the_saved_key_file_is_created_and_readable(tmp_path):
    folder = stick(tmp_path)
    key = encryption.recovery_key()
    path = keysave.write(folder, key, HEADING)
    assert path.is_file()
    assert key in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("umask", [0o022, 0o000])
def test_the_saved_key_file_is_not_group_or_world_readable(tmp_path, umask):
    folder = stick(tmp_path)
    old = os.umask(umask)
    try:
        path = keysave.write(folder, encryption.recovery_key(), HEADING)
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0


def test_a_symlink_in_place_of_the_key_file_is_not_followed(tmp_path):
    folder = stick(tmp_path)
    outside = tmp_path / "outside.txt"
    (folder / "vilna-recovery-key.txt").symlink_to(outside)
    key = encryption.recovery_key()
    path = keysave.write(folder, key, HEADING)
    assert path.name == "vilna-recovery-key-2.txt"
    assert not outside.exists()
    assert (folder / "vilna-recovery-key.txt").is_symlink()


def test_a_symlink_to_an_existing_file_is_not_overwritten(tmp_path):
    folder = stick(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me")
    (folder / "vilna-recovery-key.txt").symlink_to(outside)
    path = keysave.write(folder, encryption.recovery_key(), HEADING)
    assert path.name == "vilna-recovery-key-2.txt"
    assert outside.read_text() == "keep me"


def test_a_directory_in_place_of_the_key_file_is_skipped(tmp_path):
    folder = stick(tmp_path)
    (folder / "vilna-recovery-key.txt").mkdir()
    path = keysave.write(folder, encryption.recovery_key(), HEADING)
    assert path.name == "vilna-recovery-key-2.txt"


def test_saving_leaves_no_temporary_copy_beside_the_file(tmp_path, umask_zero):
    folder = stick(tmp_path)
    key = encryption.recovery_key()
    path = keysave.write(folder, key, HEADING)
    assert [p.name for p in folder.iterdir()] == [path.name]
    assert tree_hits(tmp_path, key) == [str(path.relative_to(tmp_path))]


def test_the_screen_and_the_vault_write_nothing_while_the_key_is_handled(screen_plan, tmp_path):
    key = encryption.recovery_key()
    vault = Vault()
    vault.put("recovery_key", key)
    confirm.parse(confirm.answer(confirm.Outcome(False, recovery_key=key)))
    eng.request_line(screen_plan, confirm.sha256(screen_plan), vault, None)
    assert tree_hits(tmp_path, key) == []
    assert tree_hits(tmp_path, KEY) == []


def test_the_engine_key_file_is_root_only_and_wiped(tmp_path):
    folder = tmp_path / "keys"
    old = os.umask(0)
    try:
        path = encryption.make_key_file(folder)
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    encryption.wipe_key_file(path)
    assert not path.exists()
    encryption.wipe_key_file(path)  # twice is harmless


def test_a_short_random_source_never_makes_a_weak_key():
    with pytest.raises(ValueError):
        encryption.recovery_key(lambda n: bytes(n - 1))


def test_generated_keys_are_distinct_and_well_formed():
    keys = {encryption.recovery_key() for _ in range(50)}
    assert len(keys) == 50
    assert all(encryption.RECOVERY_RE.match(k) for k in keys)


def test_the_step_texts_never_contain_a_generated_key(caplog):
    caplog.set_level(logging.DEBUG)
    key = encryption.recovery_key()
    log = logging.getLogger("vilna.test.d313")
    for text in confirm.TEXTS:
        log.debug("%s", text)
    assert not holds_key(caplog.text.encode(), key)
