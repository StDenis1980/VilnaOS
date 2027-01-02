# SPDX-License-Identifier: GPL-3.0-or-later
"""Plain-language reminders about updates paused to save data (tools/update_wait_notice.py)."""

import fcntl
import json
import os
import stat
import subprocess
import sys
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import update_wait_notice as notice  # noqa: E402

TOOL = TOOLS / "update_wait_notice.py"
DAY = 86400
START = 1796000000
DUE = START + 14 * DAY


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv(notice.ENABLE_ENV, "1")
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("LC_MESSAGES", raising=False)
    monkeypatch.setenv("LANG", "en_US.UTF-8")


def data(now=DUE, **changes):
    record = {"last_success": START - DAY, "waiting_since": START, "now": now}
    record.update(changes)
    return record


def decision(now=DUE, **changes):
    values = {
        "last_success": START - DAY,
        "waiting_since": START,
        "last_notice": None,
        "now": now,
    }
    values.update(changes)
    return notice.decide(**values, active=True)


def test_modules_are_loaded_from_this_tree():
    assert Path(notice.__file__).resolve() == TOOL
    assert Path(notice.base.__file__).resolve() == TOOLS / "metered_update.py"
    assert notice.NOTICE_AFTER == notice.base.NOTICE_AFTER
    assert notice.NOTICE_REPEAT == notice.base.NOTICE_REPEAT


@pytest.mark.parametrize(
    ("elapsed", "notify", "reason"),
    [
        (0, False, "waiting"),
        (13 * DAY, False, "waiting"),
        (14 * DAY - 1, False, "waiting"),
        (14 * DAY, True, "notice"),
        (14 * DAY + 1, True, "notice"),
        (100 * DAY, True, "notice"),
    ],
)
def test_fourteen_day_boundary(elapsed, notify, reason):
    result = decision(START + elapsed)
    assert (result.notify, result.reason) == (notify, reason)


@pytest.mark.parametrize(
    ("elapsed", "notify", "reason"),
    [
        (0, False, "recent"),
        (7 * DAY - 1, False, "recent"),
        (7 * DAY, True, "notice"),
        (7 * DAY + 1, True, "notice"),
    ],
)
def test_seven_day_boundary(elapsed, notify, reason):
    result = decision(DUE + elapsed, last_notice=DUE)
    assert (result.notify, result.reason) == (notify, reason)


@pytest.mark.parametrize(
    ("success", "reason", "kind"),
    [
        (None, "notice", "unknown"),
        (START - DAY, "notice", "outdated"),
        (START - 1, "notice", "outdated"),
        (START, "updated", None),
        (START + DAY, "updated", None),
        (DUE, "updated", None),
    ],
)
def test_last_successful_update(success, reason, kind):
    result = decision(last_success=success)
    assert (result.reason, result.kind) == (reason, kind)
    assert result.notify == (reason == "notice")
    if not result.notify:
        assert result.title is None and result.body is None


def test_no_waiting_update():
    assert decision(waiting_since=None).reason == "not_waiting"


@pytest.mark.parametrize("field", ["last_success", "waiting_since", "last_notice"])
def test_clock_behind_an_input_time(field):
    result = decision(**{field: DUE + 1})
    assert not result.notify
    assert result.reason == "clock_back"


@pytest.mark.parametrize(
    ("start", "days"),
    [
        (datetime(2027, 3, 20, 12, 0), 14),  # spring: clocks go forward
        (datetime(2027, 10, 25, 12, 0), 14),  # autumn: clocks go back
        (datetime(2027, 3, 25, 12, 0), 7),
        (datetime(2027, 10, 28, 12, 0), 7),
    ],
)
def test_daylight_saving_uses_elapsed_hours(start, days):
    zone = ZoneInfo("Europe/Madrid")
    local = start.replace(tzinfo=zone)
    begin = local.timestamp()
    end = datetime.fromtimestamp(begin + days * DAY, tz=zone)
    before = datetime.fromtimestamp(begin + days * DAY - 1, tz=zone)
    assert local.utcoffset() != end.utcoffset()

    def run(now):
        if days == 14:
            return notice.decide(None, local, None, now, active=True)
        return notice.decide(None, begin - 14 * DAY, local, now, active=True)

    assert not run(before).notify
    assert run(end).notify
    assert run(end.isoformat()).notify
    assert run(end.astimezone(UTC).isoformat().replace("+00:00", "Z")).notify

    # The same local wall-clock time is one hour earlier or later than 24-hour days.
    wall = local + timedelta(days=days)
    expected = wall.timestamp() >= begin + days * DAY
    assert run(wall).notify == expected


def test_repeated_hour_when_clocks_go_back():
    zone = ZoneInfo("Europe/Madrid")
    first = datetime(2027, 10, 31, 2, 30, tzinfo=zone, fold=0)
    second = first.replace(fold=1)
    a = notice.validate({"last_success": None, "waiting_since": first, "now": second})
    assert a["now"] - a["waiting_since"] == 3600
    back = notice.decide(None, second, None, first, active=True)
    assert back.reason == "clock_back"


@pytest.mark.parametrize("lang", ["uk", "en", "es"])
@pytest.mark.parametrize("success", [None, START - DAY])
def test_texts_are_plain_and_fit_a_notification(lang, success):
    result = notice.decide(success, START, None, DUE, lang=lang, active=True)
    assert result.notify
    assert (result.title, result.body) == notice.TEXTS[lang][result.kind]
    text = f"{result.title} {result.body}"
    assert len(result.title) <= 60
    assert len(result.body) <= 200
    assert unicodedata.is_normalized("NFC", text)
    assert not any(unicodedata.category(c).startswith("C") for c in text)
    jargon = (
        "metered",
        "networkmanager",
        "transactional",
        "snapshot",
        "systemd",
        "лімітне з",
        "трафік",
        "medida",
        "medido",
    )
    assert not [word for word in jargon if word in text.lower()]
    assert "Wi-Fi" in text or "wifi" in text
    if lang != "en":
        assert result.body != notice.TEXTS["en"][result.kind][1]


@pytest.mark.parametrize(
    "bad",
    [
        True,
        False,
        0,
        -1,
        float("nan"),
        float("inf"),
        10**400,
        [],
        {},
        "",
        "yesterday",
        "2027-01-01",
        "2027-01-01T10:00:00",
        "2027-02-30T10:00:00Z",
        "2027-01-01T10:00:00+99:00",
        "1" * 65,
        datetime(2027, 1, 1),
    ],
)
def test_invalid_times_are_rejected(bad):
    with pytest.raises(notice.NoticeError):
        decision(waiting_since=bad)


def test_marker_file_contents_are_accepted():
    result = decision(waiting_since=f"{START}\n")
    assert result.notify


def test_unknown_language_is_rejected():
    with pytest.raises(notice.NoticeError):
        notice.decide(None, START, None, DUE, lang="de", active=True)


def test_disabled_by_default(monkeypatch, tmp_path):
    assert notice.decide(None, START, None, DUE).reason == "disabled"
    for value in (None, "", "0", "true", "yes"):
        if value is None:
            monkeypatch.delenv(notice.ENABLE_ENV, raising=False)
        else:
            monkeypatch.setenv(notice.ENABLE_ENV, value)
        assert notice.check(data()).reason == "disabled"
    assert not (tmp_path / "state").exists()


def state_file():
    return notice.state_path()


def stored():
    return json.loads(state_file().read_text(encoding="utf-8"))


def cli(*args, stdin=None, env=None):
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        for key, value in env.items():
            if value is None:
                environment.pop(key, None)
            else:
                environment[key] = value
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        input=stdin,
        capture_output=True,
        env=environment,
        timeout=30,
        check=False,
    )


def encoded(record):
    return json.dumps(record).encode("utf-8")


def test_missing_state_then_persistent_weekly_limit(tmp_path):
    assert not state_file().exists()
    assert notice.check(data()).notify
    assert state_file() == tmp_path / "state" / "vilna" / "update-wait-notice.json"
    assert stored() == {"version": 1, "last_notice": DUE, "seen": DUE}
    assert stat.S_IMODE(state_file().stat().st_mode) == 0o600
    assert notice.check(data(DUE + 1)).reason == "recent"
    assert notice.check(data(DUE + 7 * DAY - 1)).reason == "recent"
    assert notice.check(data(DUE + 7 * DAY)).notify


def test_fallback_state_directory(tmp_path):
    home = tmp_path / "home"
    expected = home / ".local" / "state" / "vilna" / "update-wait-notice.json"
    assert notice.state_path({"HOME": str(home)}) == expected
    assert notice.state_path({"HOME": str(home), "XDG_STATE_HOME": "relative"}) == expected


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"{broken",
        b"\xff\xfe",
        b"[]",
        b'{"version":1,"last_notice":null}',
        b'{"version":2,"last_notice":null,"seen":null}',
        b'{"version":true,"last_notice":null,"seen":null}',
        b'{"version":1,"last_notice":"yesterday","seen":null}',
        b'{"version":1,"last_notice":NaN,"seen":null}',
        b'{"version":1,"last_notice":null,"last_notice":null,"seen":null}',
        b"[" * 3000,
        b"x" * (notice.MAX_STATE + 1),
    ],
)
def test_corrupt_state_pauses_for_a_week(content):
    path = state_file()
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    result = notice.check(data())
    assert not result.notify
    assert result.reason == "state_corrupt"
    assert stored()["last_notice"] == DUE
    assert notice.check(data(DUE + 7 * DAY - 1)).reason == "recent"
    assert notice.check(data(DUE + 7 * DAY)).notify


def test_rollback_after_notice_does_not_repeat_it():
    assert notice.check(data()).notify
    back = notice.check(data(DUE - 60))
    assert back.reason == "clock_back"
    assert stored()["last_notice"] == DUE - 60
    assert notice.check(data(DUE)).reason == "recent"
    assert notice.check(data(DUE - 60 + 7 * DAY - 1)).reason == "recent"
    assert notice.check(data(DUE - 60 + 7 * DAY)).notify


def test_rollback_between_checks_is_detected():
    assert notice.check(data(START + DAY)).reason == "waiting"
    assert notice.check(data(DUE + DAY)).notify
    assert notice.check(data(DUE + 9 * DAY, waiting_since=None)).reason == "not_waiting"
    assert notice.check(data(DUE + 8 * DAY)).reason == "clock_back"
    assert notice.check(data(DUE + 8 * DAY + 1)).notify


def test_clock_corrected_after_jumping_far_ahead_recovers():
    assert notice.check(data(DUE + 365 * DAY)).notify
    assert notice.check(data(DUE)).reason == "clock_back"
    assert not notice.check(data(DUE + 6 * DAY)).notify
    assert notice.check(data(DUE + 7 * DAY)).notify


def test_future_input_mark_keeps_suppressing_until_corrected():
    future = data(DUE, waiting_since=DUE + 100)
    assert notice.check(future).reason == "clock_back"
    assert notice.check(data(DUE + 50, waiting_since=DUE + 100)).reason == "clock_back"
    assert notice.check(data(DUE + 100, waiting_since=DUE + 100)).reason == "waiting"


def test_successful_update_keeps_the_weekly_limit():
    assert notice.check(data()).notify
    updated = data(DUE + DAY, last_success=DUE + DAY)
    assert notice.check(updated).reason == "updated"
    new_wait = data(DUE + 6 * DAY, last_success=DUE + DAY, waiting_since=DUE + 2 * DAY)
    assert notice.check(new_wait).reason == "waiting"
    assert stored()["last_notice"] == DUE


def test_previous_notifier_time_is_respected():
    assert notice.check(data(last_notice=DUE - DAY)).reason == "recent"
    assert stored()["last_notice"] == DUE - DAY
    assert notice.check(data(DUE + DAY, last_notice=START)).reason == "recent"
    assert notice.check(data(DUE + 6 * DAY)).notify


def test_dry_run_changes_nothing(tmp_path):
    assert notice.check(data(), dry_run=True).notify
    assert not (tmp_path / "state").exists()
    path = state_file()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"broken")
    assert notice.check(data(), dry_run=True).reason == "state_corrupt"
    assert path.read_bytes() == b"broken"


def test_delivery_is_recorded_first_and_failure_can_be_retried():
    def show(result):
        assert stored()["last_notice"] == DUE
        assert result.notify
        return False

    failed = notice.check(data(), deliver=show)
    assert failed.reason == "not_delivered"
    assert not failed.notify
    assert not state_file().exists()

    assert notice.check(data(DUE - 1, waiting_since=DUE - 1)).reason == "waiting"
    assert notice.check(data(), deliver=lambda _: False).reason == "not_delivered"
    assert stored()["last_notice"] is None
    assert notice.check(data(), deliver=lambda _: True).notify
    assert notice.check(data(DUE + 1), deliver=lambda _: True).reason == "recent"

    later = DUE + 7 * DAY
    assert notice.check(data(later), deliver=lambda _: False).reason == "not_delivered"
    assert stored()["last_notice"] == DUE


def test_write_failure_does_not_deliver(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(notice.os, "replace", fail)
    delivered = []
    with pytest.raises(notice.NoticeError):
        notice.check(data(), deliver=lambda result: delivered.append(result) or True)
    assert delivered == []
    assert not state_file().exists()
    assert not list(state_file().parent.glob(".update-wait-*"))


def test_concurrent_check_is_refused():
    path = state_file()
    with notice._locked(path), pytest.raises(notice.NoticeError, match="another check"):
        notice.check(data())
    assert notice.check(data()).notify


@pytest.mark.parametrize("kind", ["symlink", "fifo", "directory"])
def test_unsafe_state_files_are_refused(tmp_path, kind):
    path = state_file()
    path.parent.mkdir(parents=True)
    other = tmp_path / "other"
    other.write_text("keep", encoding="utf-8")
    if kind == "symlink":
        path.symlink_to(other)
    elif kind == "fifo":
        os.mkfifo(path)
    else:
        path.mkdir()
    with pytest.raises(notice.NoticeError):
        notice.check(data())
    assert other.read_text(encoding="utf-8") == "keep"


def test_cli_exit_codes_and_persistence(tmp_path):
    source = tmp_path / "input.json"
    source.write_bytes(encoded(data()))
    first = cli(str(source), "--lang", "uk")
    assert first.returncode == 1, first.stderr
    assert first.stdout.decode("utf-8").splitlines() == list(notice.TEXTS["uk"]["outdated"])
    second = cli(str(source), "--json")
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout)["reason"] == "recent"
    bad = cli(str(tmp_path / "missing.json"))
    assert bad.returncode == 2
    assert bad.stdout == b""


def test_cli_disabled_does_not_read_or_write(tmp_path):
    result = cli(str(tmp_path / "missing"), env={notice.ENABLE_ENV: None})
    assert result.returncode == 2
    assert b"switched off" in result.stderr
    assert not (tmp_path / "state").exists()


def test_cli_stdin_locale_and_dry_run(tmp_path):
    result = cli(
        "-",
        "--json",
        "--dry-run",
        stdin=encoded(data(last_success=None)),
        env={"LC_ALL": "es_ES.UTF-8"},
    )
    assert result.returncode == 1, result.stderr
    answer = json.loads(result.stdout)
    assert answer["kind"] == "unknown"
    assert answer["body"] == notice.TEXTS["es"]["unknown"][1]
    assert not (tmp_path / "state").exists()


def test_cli_uses_current_time_when_now_is_omitted():
    record = data()
    del record["now"]
    result = cli("-", "--json", stdin=encoded(record))
    assert result.returncode == 1, result.stderr


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"not json",
        b"\xff",
        b"[]",
        b"null",
        b"{}",
        b'{"last_success":null}',
        b'{"last_success":null,"waiting_since":null,"extra":1}',
        b'{"last_success":null,"waiting_since":null,"waiting_since":1}',
        b'{"last_success":null,"waiting_since":NaN}',
        b'{"last_success":null,"waiting_since":1,"now":null}',
        b"[" * 10000,
        b" " * (notice.MAX_INPUT + 1),
    ],
)
def test_cli_invalid_input(payload, tmp_path):
    result = cli("-", stdin=payload)
    assert result.returncode == 2, result.stderr
    assert result.stdout == b""
    assert b"Traceback" not in result.stderr
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize("stdin", [False, True])
def test_input_size_boundary(tmp_path, stdin):
    payload = encoded(data())
    exact = payload + b" " * (notice.MAX_INPUT - len(payload))
    source = tmp_path / "input.json"

    def run(content):
        if stdin:
            return cli("-", "--dry-run", stdin=content)
        source.write_bytes(content)
        return cli(str(source), "--dry-run")

    assert run(exact).returncode == 1
    assert run(exact + b" ").returncode == 2


def test_cli_special_inputs_and_usage(tmp_path):
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    for args in (
        [],
        [str(fifo)],
        [str(tmp_path)],
        [""],
        ["/" + "a" * 5000],
        ["-", "--lang", "de"],
        ["-", "--dry"],
    ):
        result = cli(*args, stdin=encoded(data()))
        assert result.returncode == 2, (args, result.stderr)
        assert b"Traceback" not in result.stderr


def test_cli_reports_corrupt_state_and_busy_lock():
    path = state_file()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"broken")
    result = cli("-", "--json", stdin=encoded(data()))
    assert result.returncode == 0
    assert b"corrupt state" in result.stderr
    with open(path.with_name(notice.LOCK_NAME), "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        busy = cli("-", stdin=encoded(data()))
    assert busy.returncode == 2
