# SPDX-License-Identifier: GPL-3.0-or-later
"""Stale sessions and exact scope types in net_permission.py (D380). Fictional data only."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

import pytest

from gloxi.net_permission import (
    GRANT_NAME,
    LOG_NAME,
    SCOPES,
    SESSION_NAME,
    NetPermission,
    StoreError,
    check_scope,
    covers,
)

PERSON = 1301
OTHER = 1302


class Plain(str):
    pass


class AlwaysEqual(str):
    def __eq__(self, other: object) -> bool:
        return True

    __hash__ = str.__hash__


class Named(StrEnum):
    WEB = "web"


def store(directory: Path | None, uid: int = PERSON) -> NetPermission:
    return NetPermission(uid, directory=directory)


def snapshot(directory: Path, uid: int = PERSON) -> dict[str, bytes | None]:
    base = directory / str(uid)
    return {
        name: (base / name).read_bytes() if (base / name).exists() else None
        for name in (SESSION_NAME, GRANT_NAME, LOG_NAME)
    }


@pytest.mark.parametrize("old_grant", [None, "web"])
@pytest.mark.parametrize("new_grant", [None, "weather"])
@pytest.mark.parametrize("scope", SCOPES)
def test_stale_grant_changes_nothing(
    tmp_path: Path, old_grant: str | None, new_grant: str | None, scope: str
) -> None:
    old = store(tmp_path)
    if old_grant is not None:
        old.grant(old_grant)
    new = store(tmp_path)
    if new_grant is not None:
        new.grant(new_grant)
    before = snapshot(tmp_path)
    journal = new.log()
    with pytest.raises(StoreError, match="this session has ended"):
        old.grant(scope)
    assert snapshot(tmp_path) == before
    assert new.log() == journal
    assert old.grants() == ()
    assert {g.scope for g in new.grants()} == ({new_grant} if new_grant else set())
    new.grant("news")
    assert new.allowed("news")


@pytest.mark.parametrize(
    "content",
    [None, b"", b"{", b"[]", b'{"version": 1, "uid": 1301, "session": "another"}', b"wrong-person"],
)
def test_grant_is_refused_when_session_file_is_not_current(
    tmp_path: Path, content: bytes | None
) -> None:
    p = store(tmp_path)
    p.grant("web")
    path = tmp_path / str(PERSON) / SESSION_NAME
    if content is None:
        path.unlink()
    elif content == b"wrong-person":
        path.write_text(
            '{"version": 1, "uid": 1302, "session": "' + p.session + '"}', encoding="utf-8"
        )
    else:
        path.write_bytes(content)
    before = snapshot(tmp_path)
    with pytest.raises(StoreError):
        p.grant("news")
    assert snapshot(tmp_path) == before
    assert p.grants() == ()


def test_other_person_and_memory_sessions_are_independent(tmp_path: Path) -> None:
    first = store(tmp_path, PERSON)
    store(tmp_path, OTHER)
    store(tmp_path, OTHER)
    first.grant("web")
    assert first.allowed("web")

    memory = store(None)
    store(None)
    memory.grant("news")
    assert memory.allowed("news")


@pytest.mark.parametrize("on_disk", [False, True])
@pytest.mark.parametrize(
    "value",
    [Plain("web"), Plain("all"), AlwaysEqual("cloud"), AlwaysEqual("all"), Named.WEB],
    ids=["plain", "plain-all", "always-equal", "always-equal-all", "str-enum"],
)
def test_str_subclasses_are_rejected_before_any_change(
    tmp_path: Path, on_disk: bool, value: str
) -> None:
    p = store(tmp_path if on_disk else None)
    p.grant("weather")
    grants = p.grants()
    journal = p.log()
    before = snapshot(tmp_path) if on_disk else None
    with pytest.raises(ValueError):
        check_scope(value)
    with pytest.raises(ValueError):
        p.grant(value)
    with pytest.raises(ValueError):
        p.allowed(value)
    with pytest.raises(ValueError):
        p.current(value)
    assert covers(value, "web") is False
    assert covers("all", value) is False
    assert p.grants() == grants
    assert p.log() == journal
    if on_disk:
        assert snapshot(tmp_path) == before


@pytest.mark.parametrize("scope", SCOPES)
def test_plain_strings_are_still_accepted(tmp_path: Path, scope: str) -> None:
    p = store(tmp_path)
    # A new string object with the same characters is a plain str too.
    value = "".join(["", *scope])
    assert check_scope(value) == scope
    assert p.grant(value).scope == scope
    assert p.allowed(value)
    assert covers(value, scope)
    assert p.current(value) is not None
