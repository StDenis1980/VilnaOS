# SPDX-License-Identifier: GPL-3.0-or-later
"""Upload the Vilna Flatpak repository to a bunny.net storage zone (ADR 0024).

    BUNNY_STORAGE_PASSWORD=… python3 tools/upload_bunny.py vilna-flatpak \\
        --zone vilna-flatpak --endpoint storage.bunnycdn.com

Every file under the folder goes to the same path in the storage zone, with
the zone's own password (not the account API key), over the Edge Storage
API. The order matters for people who update while we upload: first the
objects and deltas, then the refs and the rest, and only at the very end
``summary.sig`` and ``summary``, which tell Flatpak what is new. So a client
never sees a summary that points at objects that are not there yet. Old
objects stay on the server; that does no harm, Flatpak only follows the
summary. Stdlib only, so it runs in CI as it is.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Written last, in this order: Flatpak reads the summary and checks it with its .sig.
LAST = ("summary.idx", "summary.idx.sig", "summary.sig", "summary")
FIRST_DIRS = ("objects", "deltas")
MAX_FILES = 200_000
TIMEOUT = 600
RETRIES = 6
WORKERS = 8
PROGRESS_EVERY = 200


class UploadError(Exception):
    pass


def ordered_files(root: Path, since: Path | None = None) -> list[Path]:
    """Relative paths, in the order they must be uploaded.

    With ``since`` (a marker file), only files changed after it: the rest
    came from the server and are already there."""
    if not root.is_dir():
        raise UploadError(f"{root} is not a folder")
    files = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise UploadError(f"{path} is a symbolic link; the repository has none")
        if path.is_file():
            if since is not None and path.stat().st_mtime_ns <= since.stat().st_mtime_ns:
                continue
            files.append(path.relative_to(root))
            if len(files) > MAX_FILES:
                raise UploadError(f"more than {MAX_FILES} files under {root}")
    if not any(f.name == "summary" for f in files):
        raise UploadError(f"{root} has no summary: not a Flatpak repository")

    def rank(rel: Path) -> tuple[int, str]:
        name = rel.as_posix()
        if rel.name in LAST:
            return (2 + LAST.index(rel.name), name)
        if any(part in FIRST_DIRS for part in rel.parts[:-1]):
            return (0, name)
        return (1, name)

    return sorted(files, key=rank)


def check_name(value: str, what: str) -> str:
    allowed = set("abcdefghijklmnopqrstuvwxyz0123456789-.")
    if not value or not set(value.lower()) <= allowed or value.startswith((".", "-")):
        raise UploadError(f"not a bunny.net {what}: {value!r}")
    return value


def url_for(endpoint: str, zone: str, rel: Path) -> str:
    path = "/".join(urllib.parse.quote(part) for part in rel.parts)
    return f"https://{endpoint}/{zone}/{path}"


Send = Callable[[urllib.request.Request], int]
# Is this public address already there with this size? (objects never change)
Exists = Callable[[str, int], bool]


def _exists(url: str, size: int) -> bool:
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return (
                response.status == 200 and int(response.headers.get("Content-Length", -1)) == size
            )
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _send(request: urllib.request.Request) -> int:
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.status


def upload(
    root: Path,
    zone: str,
    endpoint: str,
    password: str,
    *,
    since: Path | None = None,
    skip_at: str | None = None,
    workers: int = WORKERS,
    exists: Exists = _exists,
    send: Send = _send,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> int:
    zone = check_name(zone, "storage zone name")
    endpoint = check_name(endpoint, "storage endpoint")
    if not password:
        raise UploadError("no storage zone password (BUNNY_STORAGE_PASSWORD)")
    files = ordered_files(root, since)
    lock = threading.Lock()
    counts = {"skipped": 0, "done": 0}

    def put(rel: Path) -> None:
        # An object is named by its content: the same name and size on the
        # public address means the very same file, so it is not sent again.
        if skip_at and rel.parts[:2] == ("repo", "objects"):
            size = (root / rel).stat().st_size
            if exists(
                skip_at.rstrip("/") + "/" + "/".join(urllib.parse.quote(p) for p in rel.parts), size
            ):
                with lock:
                    counts["skipped"] += 1
                return
        data = (root / rel).read_bytes()
        request = urllib.request.Request(
            url_for(endpoint, zone, rel),
            data=data,
            method="PUT",
            headers={
                "AccessKey": password,
                "Content-Type": "application/octet-stream",
                "Checksum": hashlib.sha256(data).hexdigest().upper(),
            },
        )
        for attempt in range(1, RETRIES + 1):
            try:
                status = send(request)
            except (urllib.error.URLError, OSError) as e:
                # Never print the request: its headers hold the password.
                status, reason = None, getattr(e, "code", None) or type(e).__name__
            else:
                reason = status
            if status in (200, 201):
                break
            if attempt == RETRIES:
                raise UploadError(f"{rel.as_posix()}: upload failed ({reason})")
            sleep(min(2**attempt, 30))
        with lock:
            counts["done"] += 1
            if counts["done"] % PROGRESS_EVERY == 0:
                log(f"{counts['done'] + counts['skipped']} of {len(files)} files handled")

    # Objects and deltas, then refs and the rest, each side by side (nothing
    # points at them before the summary); the summary files one by one at the end.
    def first(rel: Path) -> bool:
        return any(part in FIRST_DIRS for part in rel.parts[:-1])

    tail = [rel for rel in files if rel.name in LAST]
    phases = [
        [rel for rel in files if rel.name not in LAST and first(rel)],  # objects, deltas
        [rel for rel in files if rel.name not in LAST and not first(rel)],  # refs, the rest
    ]
    for phase in phases:  # a phase ends before the next begins
        if workers > 1 and len(phase) > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for future in [pool.submit(put, rel) for rel in phase]:
                    future.result()  # the first failure stops before the summary
        else:
            for rel in phase:
                put(rel)
    for rel in tail:
        put(rel)
    skipped = counts["skipped"]
    log(f"uploaded {len(files) - skipped} files to {zone}, {skipped} already there, summary last")
    return len(files) - skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "folder", type=Path, help="the folder to upload (repo/ and the .flatpakref)"
    )
    parser.add_argument("--zone", required=True, help="storage zone name")
    parser.add_argument("--endpoint", default="storage.bunnycdn.com", help="storage region host")
    parser.add_argument(
        "--since",
        type=Path,
        help="a marker file: upload only what changed after it (the rest is mirrored)",
    )
    parser.add_argument(
        "--skip-at",
        help="public address of the zone: objects already there with the same size are skipped",
    )
    parser.add_argument(
        "--workers", type=int, default=WORKERS, help="uploads side by side (summary stays last)"
    )
    args = parser.parse_args(argv)
    try:
        password = os.environ.get("BUNNY_STORAGE_PASSWORD", "")
        upload(
            args.folder,
            args.zone,
            args.endpoint,
            password,
            since=args.since,
            skip_at=args.skip_at,
            workers=max(1, args.workers),
        )
    except (UploadError, OSError) as e:
        print(f"upload_bunny: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
