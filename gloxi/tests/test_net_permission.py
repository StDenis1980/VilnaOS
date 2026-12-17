# SPDX-License-Identifier: GPL-3.0-or-later
"""Once-per-session internet permission (D144). No network, no security-layer calls."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
from pathlib import Path

import pytest

from gloxi.net_permission import (
    FIRST_UID,
    FLAG_ENV,
    LAST_UID,
    MAX_TTL_SECONDS,
    NO_DATA,
    NO_PERMISSION,
    SCOPES,
    Grant,
    LogEntry,
    NetPermission,
    StoreError,
    cap_ttl,
    check_scope,
    check_uid,
    covers,
    default_state_dir,
    no_data_result,
    no_permission_result,
    session_permission_enabled,
)

# Fictional people only. Uids in the range of a person's account.
MARTA = 1042
OLENA = 1088

# The 15 languages of Gloxi, for people-facing keys (English source strings).
LANGUAGES = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)

# The security layer's former name, spelled in parts so tools/check_old_name.py
# finds no old name in the repository while these tests prove it is gone.
OLD_NAME = "her" + "kos"


class FakeClock:
    """A clock the tests can move, including backwards."""

    def __init__(self, monotonic: float = 1_000.0, wall: float = 1_800_000_000.0) -> None:
        self._mono = float(monotonic)
        self._wall = float(wall)

    def monotonic(self) -> float:
        return self._mono

    def wall(self) -> float:
        return self._wall

    def advance(self, seconds: float) -> None:
        self._mono += seconds
        self._wall += seconds

    def set_wall(self, wall: float) -> None:
        self._wall = float(wall)

    def set_mono(self, monotonic: float) -> None:
        self._mono = float(monotonic)


def store(tmp_path: Path | None, uid: int = MARTA, clock: FakeClock | None = None) -> NetPermission:
    directory = tmp_path if tmp_path is not None else None
    return NetPermission(uid, directory=directory, clock=clock or FakeClock())


# -- helpers ----------------------------------------------------------------


def test_covers_all_and_not_the_other_way():
    assert covers("all", "web")
    assert covers("all", "weather")
    assert covers("all", "news")
    assert covers("all", "all")
    assert covers("weather", "weather")
    assert not covers("weather", "web")
    assert not covers("weather", "news")
    assert not covers("weather", "all")
    assert not covers("web", "weather")
    assert not covers("news", "web")
    assert not covers("cloud", "weather")
    assert not covers("weather", "cloud")
    assert not covers("", "weather")


@pytest.mark.parametrize("uid", [0, 999, 60000, 65534, True, False, "1042", 1042.0, -1])
def test_uid_is_only_a_persons(uid):
    with pytest.raises(ValueError, match="not a person's uid"):
        check_uid(uid)
    with pytest.raises(ValueError):
        NetPermission(uid)


@pytest.mark.parametrize("uid", [FIRST_UID, MARTA, OLENA, LAST_UID])
def test_a_persons_uid_is_accepted(uid):
    assert check_uid(uid) == uid
    assert NetPermission(uid).uid == uid


@pytest.mark.parametrize("scope", ["Web", "WEATHER", "cloud", "", "search", None, 1, True])
def test_unknown_scope_is_rejected(scope):
    with pytest.raises(ValueError, match="scope"):
        check_scope(scope)
    perm = NetPermission(MARTA, clock=FakeClock())
    with pytest.raises(ValueError):
        perm.grant(scope)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        perm.allowed(scope)  # type: ignore[arg-type]


@pytest.mark.parametrize("ttl", [0, -1, True, False, "hour", float("nan"), float("inf"), object()])
def test_bad_ttl_is_rejected(ttl):
    with pytest.raises(ValueError, match="ttl"):
        cap_ttl(ttl)


def test_ttl_is_capped_at_eight_hours():
    assert cap_ttl(None) == MAX_TTL_SECONDS
    assert cap_ttl(60) == 60
    assert cap_ttl(MAX_TTL_SECONDS) == MAX_TTL_SECONDS
    assert cap_ttl(MAX_TTL_SECONDS + 1) == MAX_TTL_SECONDS
    assert cap_ttl(24 * 3600) == MAX_TTL_SECONDS


# -- grant, scope, revoke ----------------------------------------------------


def test_grant_state_has_granted_at_expires_and_scope(tmp_path):
    clock = FakeClock()
    perm = store(tmp_path, clock=clock)
    grant = perm.grant("weather", ttl=3600)
    assert isinstance(grant, Grant)
    assert grant.granted_at == clock.wall()
    assert grant.expires == clock.wall() + 3600
    assert grant.scope == "weather"
    assert grant.uid == MARTA
    assert grant.session == perm.session
    assert perm.allowed("weather")
    assert perm.current("weather") == grant


def test_end_of_session_ttl_is_capped_at_eight_hours(tmp_path):
    clock = FakeClock()
    perm = store(tmp_path, clock=clock)
    grant = perm.grant("news")
    assert grant.expires == clock.wall() + MAX_TTL_SECONDS
    clock.advance(MAX_TTL_SECONDS - 1)
    assert perm.allowed("news")
    clock.advance(2)
    assert not perm.allowed("news")


def test_a_longer_ttl_still_ends_at_eight_hours(tmp_path):
    clock = FakeClock()
    perm = store(tmp_path, clock=clock)
    grant = perm.grant("web", ttl=12 * 3600)
    assert grant.expires - grant.granted_at == MAX_TTL_SECONDS
    clock.advance(MAX_TTL_SECONDS)
    assert not perm.allowed("web")


@pytest.mark.parametrize("scope", SCOPES)
def test_each_scope_can_be_granted(scope):
    perm = NetPermission(MARTA, clock=FakeClock())
    perm.grant(scope)
    assert perm.allowed(scope)
    if scope == "all":
        assert perm.allowed("web")
        assert perm.allowed("weather")
        assert perm.allowed("news")
    else:
        others = [name for name in SCOPES if name not in (scope, "all")]
        for other in others:
            assert not perm.allowed(other)
        assert not perm.allowed("all")


def test_weather_grant_does_not_become_all():
    perm = NetPermission(MARTA, clock=FakeClock())
    perm.grant("weather")
    assert perm.allowed("weather")
    assert not perm.allowed("all")
    assert not perm.allowed("web")
    assert not perm.allowed("news")


def test_two_scopes_can_be_granted_together():
    perm = NetPermission(MARTA, clock=FakeClock())
    perm.grant("weather")
    perm.grant("news")
    assert perm.allowed("weather")
    assert perm.allowed("news")
    assert not perm.allowed("web")
    assert not perm.allowed("all")
    assert {g.scope for g in perm.grants()} == {"weather", "news"}


def test_revoke_is_one_call_and_clears_every_scope():
    perm = NetPermission(MARTA, clock=FakeClock())
    perm.grant("weather")
    perm.grant("web")
    assert perm.revoke() is True
    assert not perm.allowed("weather")
    assert not perm.allowed("web")
    assert not perm.allowed("all")
    assert perm.grants() == ()
    assert perm.revoke() is False
    perm.grant("news")
    assert perm.allowed("news")


def test_nothing_is_allowed_before_a_grant():
    perm = NetPermission(MARTA, clock=FakeClock())
    for scope in SCOPES:
        assert not perm.allowed(scope)
    assert perm.current() is None
    assert perm.grants() == ()


def test_honest_no_data_when_there_is_no_permission():
    result = no_permission_result()
    assert result["available"] is False
    assert result["reason"] == "no_permission"
    assert result["message"] == NO_PERMISSION
    assert "invent" not in result["message"].lower()
    empty = no_data_result("no_network")
    assert empty == {"available": False, "reason": "no_network", "message": NO_DATA}


@pytest.mark.parametrize("lang", LANGUAGES)
def test_people_facing_texts_are_english_keys(lang):
    # Translations are a later catalogue update; the source key stays English.
    assert lang  # the 15 languages are listed so a missing one is noticed
    assert NO_DATA == "No data."
    assert "Internet access" in NO_PERMISSION
    assert "session" in NO_PERMISSION
    assert OLD_NAME not in NO_PERMISSION.casefold()
    assert OLD_NAME not in NO_DATA.casefold()


# -- session, restart, two uids ----------------------------------------------


def test_a_session_is_one_appearance_of_gloxid(tmp_path):
    first = store(tmp_path)
    first.grant("all")
    assert first.allowed("weather")
    second = store(tmp_path)
    assert first.session != second.session
    assert not second.allowed("weather")
    assert not second.allowed("all")
    # The first object re-reads the session file of the new appearance.
    assert not first.allowed("weather")


def test_a_restart_does_not_keep_the_grant(tmp_path):
    clock = FakeClock()
    first = NetPermission(MARTA, directory=tmp_path, clock=clock)
    first.grant("news", ttl=3600)
    session = first.session
    del first
    restarted = NetPermission(MARTA, directory=tmp_path, clock=clock)
    assert restarted.session != session
    assert not restarted.allowed("news")
    assert restarted.current("news") is None


def test_memory_only_store_is_empty_after_a_new_object():
    clock = FakeClock()
    first = NetPermission(MARTA, clock=clock)
    first.grant("web")
    second = NetPermission(MARTA, clock=clock)
    assert not second.allowed("web")
    # Without files, the first object is still the same appearance in memory.
    assert first.allowed("web")


def test_two_uids_do_not_share_a_grant(tmp_path):
    clock = FakeClock()
    marta = NetPermission(MARTA, directory=tmp_path, clock=clock)
    olena = NetPermission(OLENA, directory=tmp_path, clock=clock)
    marta.grant("weather")
    assert marta.allowed("weather")
    assert not olena.allowed("weather")
    assert not olena.allowed("all")
    olena.grant("news")
    assert olena.allowed("news")
    assert not olena.allowed("weather")
    assert not marta.allowed("news")
    assert marta.allowed("weather")
    assert marta.uid != olena.uid
    assert (tmp_path / str(MARTA)).is_dir()
    assert (tmp_path / str(OLENA)).is_dir()


def test_a_grant_file_copied_to_another_person_is_ignored(tmp_path):
    clock = FakeClock()
    marta = NetPermission(MARTA, directory=tmp_path, clock=clock)
    marta.grant("all")
    olena = NetPermission(OLENA, directory=tmp_path, clock=clock)
    src = tmp_path / str(MARTA) / "grant.json"
    dest = tmp_path / str(OLENA) / "grant.json"
    dest.write_bytes(src.read_bytes())
    assert not olena.allowed("all")
    assert not olena.allowed("weather")
    # Marta's own grant is still hers.
    assert marta.allowed("weather")


def test_a_changed_session_file_withdraws_the_grant(tmp_path):
    """The grant file is left as it is; only the session of this appearance changes."""
    perm = store(tmp_path)
    perm.grant("weather")
    path = tmp_path / str(MARTA) / "session.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["session"] = "other-appearance"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not perm.allowed("weather")
    assert perm.current("weather") is None


def test_session_ids_are_not_reused(tmp_path):
    seen = {store(tmp_path).session for _ in range(8)}
    # Each appearance starts a new session; leftover files are not reused.
    assert len(seen) == 8
    assert all(len(item) == 32 and item.isalnum() for item in seen)


# -- clock going backward ----------------------------------------------------


def test_clock_going_backward_past_the_grant_withdraws_it(tmp_path):
    clock = FakeClock(wall=1_800_000_000.0)
    perm = store(tmp_path, clock=clock)
    perm.grant("web", ttl=3600)
    assert perm.allowed("web")
    clock.set_wall(1_800_000_000.0 - 60)
    assert not perm.allowed("web")


def test_an_expired_grant_is_not_revived_when_the_clock_jumps_back(tmp_path):
    clock = FakeClock()
    start = clock.wall()
    perm = store(tmp_path, clock=clock)
    perm.grant("weather", ttl=60)
    clock.advance(120)
    assert not perm.allowed("weather")
    clock.set_wall(start)
    clock.set_mono(1_000.0)
    assert not perm.allowed("weather")


def test_monotonic_expiry_does_not_depend_on_a_wall_jump_forward(tmp_path):
    clock = FakeClock()
    perm = store(tmp_path, clock=clock)
    perm.grant("news", ttl=60)
    # Wall jumps far ahead, but that also expires the wall deadline.
    clock.set_wall(clock.wall() + 10_000)
    assert not perm.allowed("news")


def test_monotonic_clock_expiry_without_moving_the_wall(tmp_path):
    clock = FakeClock()
    perm = store(tmp_path, clock=clock)
    perm.grant("web", ttl=30)
    clock.set_mono(clock.monotonic() + 30)
    assert not perm.allowed("web")


def test_grant_refresh_replaces_the_ttl(tmp_path):
    clock = FakeClock()
    perm = store(tmp_path, clock=clock)
    first = perm.grant("weather", ttl=30)
    clock.advance(20)
    second = perm.grant("weather", ttl=60)
    assert second.granted_at > first.granted_at
    clock.advance(20)
    # The first TTL of 30 s would already have ended; the new one has not.
    assert perm.allowed("weather")
    clock.advance(50)
    assert not perm.allowed("weather")


# -- log ---------------------------------------------------------------------


def test_log_records_when_and_what_was_allowed(tmp_path):
    clock = FakeClock()
    perm = store(tmp_path, clock=clock)
    grant = perm.grant("weather", ttl=120)
    entries = perm.log()
    assert len(entries) == 1
    entry = entries[0]
    assert isinstance(entry, LogEntry)
    assert entry.action == "granted"
    assert entry.scope == "weather"
    assert entry.uid == MARTA
    assert entry.session == perm.session
    assert entry.at == grant.granted_at
    assert entry.expires == grant.expires
    assert entry.text == "Internet access for weather was allowed."
    assert OLD_NAME not in entry.text.casefold()


def test_log_records_revocation_and_survives_a_restart(tmp_path):
    clock = FakeClock()
    first = store(tmp_path, clock=clock)
    first.grant("web")
    first.grant("news")
    first.revoke()
    actions = [(e.action, e.scope) for e in first.log()]
    assert actions == [
        ("granted", "web"),
        ("granted", "news"),
        ("revoked", "web"),
        ("revoked", "news"),
    ]
    clock.advance(1)
    second = store(tmp_path, clock=clock)
    # History stays; the grant itself does not.
    assert not second.allowed("web")
    history = [(e.action, e.scope, e.uid) for e in second.log()]
    assert history == [
        ("granted", "web", MARTA),
        ("granted", "news", MARTA),
        ("revoked", "web", MARTA),
        ("revoked", "news", MARTA),
    ]


def test_two_uids_do_not_share_a_log(tmp_path):
    clock = FakeClock()
    marta = NetPermission(MARTA, directory=tmp_path, clock=clock)
    olena = NetPermission(OLENA, directory=tmp_path, clock=clock)
    marta.grant("weather")
    olena.grant("news")
    assert all(e.uid == MARTA and e.scope == "weather" for e in marta.log())
    assert all(e.uid == OLENA and e.scope == "news" for e in olena.log())


def test_log_texts_cover_every_scope():
    perm = NetPermission(MARTA, clock=FakeClock())
    for scope in SCOPES:
        perm.grant(scope)
    texts = {e.scope: e.text for e in perm.log() if e.action == "granted"}
    assert texts["web"] == "Internet access for web search was allowed."
    assert texts["weather"] == "Internet access for weather was allowed."
    assert texts["news"] == "Internet access for news was allowed."
    assert texts["all"] == "Internet access was allowed for this session."
    perm.revoke()
    assert perm.log()[-1].text == "The internet permission was withdrawn."


# -- damaged files, isolation ------------------------------------------------


def test_a_damaged_grant_file_does_not_restore_access(tmp_path):
    clock = FakeClock()
    perm = store(tmp_path, clock=clock)
    perm.grant("all")
    path = tmp_path / str(MARTA) / "grant.json"
    path.write_text("{not json", encoding="utf-8")
    assert not perm.allowed("all")
    # A new grant can still be written.
    perm.grant("weather")
    assert perm.allowed("weather")


@pytest.mark.parametrize(
    "payload",
    [
        {
            "version": 99,
            "uid": MARTA,
            "session": "keep",
            "grants": [
                {
                    "scope": "weather",
                    "granted_at": 1_800_000_000.0,
                    "granted_mono": 1000.0,
                    "expires": 1_800_003_600.0,
                    "ttl": 3600,
                }
            ],
        },
        {"version": 1, "uid": OLENA, "session": "keep", "grants": []},
        ["not", "an", "object"],
        {"version": 1, "uid": MARTA, "session": "keep", "grants": "nope"},
        {
            "version": 1,
            "uid": MARTA,
            "session": "keep",
            "grants": [
                {"scope": "weather", "granted_at": 1, "granted_mono": 1, "expires": 0, "ttl": 10}
            ],
        },
        {
            "version": 1,
            "uid": MARTA,
            "session": "keep",
            "grants": [
                {
                    "scope": "weather",
                    "granted_at": 1,
                    "granted_mono": 1,
                    "expires": 100,
                    "ttl": MAX_TTL_SECONDS + 1,
                }
            ],
        },
    ],
)
def test_a_foreign_or_broken_grant_payload_is_ignored(tmp_path, payload):
    clock = FakeClock()
    perm = store(tmp_path, clock=clock)
    path = tmp_path / str(MARTA) / "grant.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and payload.get("session") == "keep":
        payload = dict(payload)
        payload["session"] = data["session"]
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert not perm.allowed("weather")
    assert not perm.allowed("all")


def test_grant_file_is_mode_600(tmp_path):
    perm = store(tmp_path)
    perm.grant("web")
    for name in ("grant.json", "log.json", "session.json"):
        mode = stat.S_IMODE((tmp_path / str(MARTA) / name).stat().st_mode)
        assert mode == 0o600


def test_symlink_directory_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    # A symlink as the person folder must not be followed as a store.
    person = tmp_path / "parent"
    person.mkdir()
    (person / str(MARTA)).symlink_to(real)
    with pytest.raises(StoreError):
        NetPermission(MARTA, directory=person, clock=FakeClock())


def test_oversized_grant_file_is_ignored(tmp_path):
    perm = store(tmp_path)
    perm.grant("all")
    path = tmp_path / str(MARTA) / "grant.json"
    path.write_bytes(b"{" + b"x" * (1_048_576 + 10))
    assert not perm.allowed("all")


# -- races -------------------------------------------------------------------


def test_concurrent_revoke_wins_for_later_checks(tmp_path):
    perm = store(tmp_path)
    perm.grant("all")
    started = threading.Event()
    hold = threading.Event()
    errors: list[BaseException] = []

    def checker() -> None:
        try:
            started.set()
            hold.wait(timeout=2)
            # After revoke has returned, later checks must be false.
            time.sleep(0.05)
            assert not perm.allowed("weather")
        except BaseException as exc:  # noqa: BLE001 - collect and fail below
            errors.append(exc)

    threads = [threading.Thread(target=checker) for _ in range(8)]
    for thread in threads:
        thread.start()
    started.wait(timeout=2)
    hold.set()
    assert perm.revoke() is True
    for thread in threads:
        thread.join(timeout=2)
    assert not errors
    assert not perm.allowed("all")


def test_concurrent_grants_and_a_final_revoke_are_consistent(tmp_path):
    perm = store(tmp_path)
    errors: list[BaseException] = []
    scopes = ["web", "weather", "news", "all"]

    def worker(scope: str) -> None:
        try:
            for _ in range(40):
                perm.grant(scope, ttl=120)
                perm.allowed(scope)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(scope,)) for scope in scopes for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    # Every worker must be done before the revoke: a worker still running on a
    # slow machine would grant again after it and make the final check fail.
    assert not [t for t in threads if t.is_alive()]
    assert not errors
    assert perm.revoke() is True
    for scope in SCOPES:
        assert not perm.allowed(scope)
    # The file is still valid JSON for this person and this session.
    path = tmp_path / str(MARTA) / "grant.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["uid"] == MARTA
    assert data["session"] == perm.session
    assert data["grants"] == []


def test_two_threads_grant_different_scopes(tmp_path):
    perm = store(tmp_path)
    errors: list[BaseException] = []

    def grant_one(scope: str) -> None:
        try:
            perm.grant(scope)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    one = threading.Thread(target=grant_one, args=("weather",))
    two = threading.Thread(target=grant_one, args=("news",))
    one.start()
    two.start()
    one.join(timeout=2)
    two.join(timeout=2)
    assert not errors
    assert perm.allowed("weather")
    assert perm.allowed("news")


# -- flag, default off -------------------------------------------------------


def test_flag_is_off_by_default():
    assert session_permission_enabled(env={}) is False
    assert session_permission_enabled(env={"OTHER": "1"}) is False
    assert session_permission_enabled(config_text="") is False
    assert session_permission_enabled(config_text="[network]\n") is False


@pytest.mark.parametrize("name", FLAG_ENV)
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1", True),
        ("true", True),
        ("YES", True),
        ("on", True),
        ("0", False),
        ("false", False),
        ("no", False),
        ("off", False),
        ("maybe", False),
        ("", False),
    ],
)
def test_flag_environment(name, raw, expected):
    assert session_permission_enabled(env={name: raw}) is expected


def test_gloxi_env_wins_over_vilna_and_config():
    env = {
        "GLOXI_NETWORK_SESSION_PERMISSION": "0",
        "VILNA_NETWORK_SESSION_PERMISSION": "1",
    }
    assert session_permission_enabled(env=env, config_value=True) is False


def test_config_table_enables_the_flag():
    text = "[network]\nsession_permission = true\n"
    assert session_permission_enabled(env={}, config_text=text) is True
    assert (
        session_permission_enabled(env={}, config_text="[network]\nsession_permission = false\n")
        is False
    )
    # A broken file leaves the flag off.
    assert session_permission_enabled(env={}, config_text="[network\n") is False
    assert session_permission_enabled(env={}, config_text="network = 1\n") is False
    # A string in the table is accepted only when it is a known true/false word.
    assert (
        session_permission_enabled(env={}, config_text='[network]\nsession_permission = "yes"\n')
        is True
    )
    assert (
        session_permission_enabled(env={}, config_text='[network]\nsession_permission = "maybe"\n')
        is False
    )


def test_default_state_dir_uses_the_caller_parent():
    path = default_state_dir(MARTA, parent=Path("/var/tmp/gloxi-state"))
    assert path == Path("/var/tmp/gloxi-state") / "net_permission" / str(MARTA)


def test_default_state_dir_uses_env_and_never_picks_system_path_alone(monkeypatch, tmp_path):
    monkeypatch.delenv("STATE_DIRECTORY", raising=False)
    monkeypatch.delenv("GLOXI_STATE_DIRECTORY", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    path = default_state_dir(MARTA, env=os.environ)
    assert path == tmp_path / "state" / "gloxi" / "net_permission" / str(MARTA)
    assert not path.exists()  # the helper does not write


def test_default_state_dir_rejects_a_bad_uid():
    with pytest.raises(ValueError):
        default_state_dir(0, parent=Path("/tmp"))


def test_module_does_not_import_the_network_tool_or_the_security_layer():
    import gloxi.net_permission as module

    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "allow_cloud" not in source
    assert "SandroClient" not in source
    assert "systemctl" not in source
    assert "IPAddressAllow" not in source
