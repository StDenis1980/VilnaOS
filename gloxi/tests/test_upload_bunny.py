# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/upload_bunny.py: the Vilna Flatpak repository goes to bunny.net, summary last."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "upload_bunny.py"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("upload_bunny_tool", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    out = tmp_path / "vilna-flatpak"
    for rel in [
        "repo/summary",
        "repo/summary.sig",
        "repo/config",
        "repo/refs/heads/app/io.github.stdenis1980.Gloxi/x86_64/master",
        "repo/objects/ab/cdef.filez",
        "repo/deltas/xy/z/superblock",
        "io.github.stdenis1980.Gloxi.flatpakref",
        "vilna.flatpakrepo",
    ]:
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(rel.encode())
    return out


def _upload(tool, repo, statuses=None):
    sent = []
    statuses = list(statuses or [])

    def send(request):
        sent.append(request)
        if statuses:
            result = statuses.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        return 201

    n = tool.upload(
        repo,
        "vilna-flatpak",
        "storage.bunnycdn.com",
        "secret",
        send=send,
        sleep=lambda s: None,
        log=lambda m: None,
    )
    return n, sent


def test_objects_first_summary_last(tool, repo):
    n, sent = _upload(tool, repo)
    urls = [r.full_url for r in sent]
    assert n == 8 == len(urls)
    base = "https://storage.bunnycdn.com/vilna-flatpak/"
    assert urls[-2:] == [base + "repo/summary.sig", base + "repo/summary"]
    assert set(urls[:2]) == {
        base + "repo/objects/ab/cdef.filez",
        base + "repo/deltas/xy/z/superblock",
    }
    assert base + "io.github.stdenis1980.Gloxi.flatpakref" in urls


def test_each_request_carries_the_password_and_checksum(tool, repo):
    _, sent = _upload(tool, repo)
    for request in sent:
        assert request.get_method() == "PUT"
        assert request.get_header("Accesskey") == "secret"
        assert request.get_header("Checksum") == hashlib.sha256(request.data).hexdigest().upper()


def test_retries_then_fails_without_showing_the_password(tool, repo):
    with pytest.raises(tool.UploadError) as e:
        _upload(
            tool,
            repo,
            [500, urllib.error.URLError("down")] + [503] * (tool.RETRIES - 3) + [401],
        )
    assert "secret" not in str(e.value)
    assert "401" in str(e.value)


def test_a_retry_that_works(tool, repo):
    n, sent = _upload(tool, repo, [503])
    assert n == 8 and len(sent) == 9


def test_not_a_repository(tool, tmp_path):
    (tmp_path / "x").write_text("x")
    with pytest.raises(tool.UploadError):
        tool.upload(tmp_path, "zone", "storage.bunnycdn.com", "p", send=lambda r: 201)


@pytest.mark.parametrize(
    ("zone", "endpoint", "password"),
    [
        ("", "storage.bunnycdn.com", "p"),
        ("a/b", "storage.bunnycdn.com", "p"),
        ("zone", "evil.example/x", "p"),
        ("zone", "storage.bunnycdn.com", ""),
    ],
)
def test_bad_settings(tool, repo, zone, endpoint, password):
    with pytest.raises(tool.UploadError):
        tool.upload(repo, zone, endpoint, password, send=lambda r: 201)


def test_cli_without_password(tool, repo, monkeypatch, capsys):
    monkeypatch.delenv("BUNNY_STORAGE_PASSWORD", raising=False)
    assert tool.main([str(repo), "--zone", "vilna-flatpak"]) == 1
    assert "BUNNY_STORAGE_PASSWORD" in capsys.readouterr().err


def test_the_index_goes_before_the_summary_and_a_marker_skips_mirrored_files(tool, repo):
    import os

    for rel in ("repo/summary.idx", "repo/summary.idx.sig"):
        (repo / rel).write_bytes(b"x")
    marker = repo.parent / "marker"
    marker.write_bytes(b"")
    old = marker.stat().st_mtime_ns - 10**9
    for path in repo.rglob("*"):
        if path.is_file():
            os.utime(path, ns=(old, old))
    changed = [
        repo / "repo/objects/ab/cdef.filez",
        repo / "repo/summary.idx",
        repo / "repo/summary.idx.sig",
        repo / "repo/summary.sig",
        repo / "repo/summary",
    ]
    new = marker.stat().st_mtime_ns + 10**9
    for path in changed:
        os.utime(path, ns=(new, new))
    files = tool.ordered_files(repo, marker)
    assert [f.as_posix() for f in files] == [
        "repo/objects/ab/cdef.filez",
        "repo/summary.idx",
        "repo/summary.idx.sig",
        "repo/summary.sig",
        "repo/summary",
    ]


def test_objects_already_on_the_public_address_are_not_sent_again(tool, repo):
    asked = []

    def exists(url, size):
        asked.append((url, size))
        return "objects/" in url

    sent = []
    n = tool.upload(
        repo,
        "vilna-flatpak",
        "storage.bunnycdn.com",
        "secret",
        skip_at="https://flatpak.example.org/",
        exists=exists,
        send=lambda r: sent.append(r.full_url) or 201,
        sleep=lambda s: None,
        log=lambda m: None,
    )
    assert asked and all(
        u.startswith("https://flatpak.example.org/repo/objects/") for u, _ in asked
    )
    assert not any("/objects/" in u for u in sent)
    assert sent[-1].endswith("repo/summary")
    assert n == len(sent)


def test_uploads_run_side_by_side_but_the_summary_is_last_and_a_failure_stops_it(tool, repo):
    import threading

    for i in range(20):
        path = repo / f"repo/objects/{i:02d}/o.filez"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    threads, sent = set(), []

    def send(request):
        threads.add(threading.get_ident())
        sent.append(request.full_url)
        return 201

    tool.upload(repo, "z", "storage.bunnycdn.com", "p", send=send, workers=4, log=lambda m: None)
    assert sent[-1].endswith("repo/summary") and sent[-2].endswith("repo/summary.sig")
    last_object = max(i for i, u in enumerate(sent) if "/objects/" in u)
    first_other = min(i for i, u in enumerate(sent) if "/refs/" in u or u.endswith("/config"))
    assert last_object < first_other  # objects are all there before the refs

    seen = []

    def failing(request):
        seen.append(request.full_url)
        return 500 if "/objects/05/" in request.full_url else 201

    with pytest.raises(tool.UploadError):
        tool.upload(
            repo,
            "z",
            "storage.bunnycdn.com",
            "p",
            send=failing,
            workers=4,
            sleep=lambda s: None,
            log=lambda m: None,
        )
    assert not any(u.endswith("repo/summary") for u in seen)
