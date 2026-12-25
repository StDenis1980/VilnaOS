# SPDX-License-Identifier: GPL-3.0-or-later
"""Voice models on disk: downloaded only after a yes, checked, unpacked safely.

Layout, next to the language model (``gloxi.engine.models_dir``)::

    ~/.local/share/gloxi/models/voice/
        sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/   files downloaded one by one
        silero-vad/silero_vad.onnx                    single file
        ukrainian-word-stress/stress.trie, LICENSE    the files taken from a wheel
        <folder>/.gloxi-pack                          the SHA-256 it came from (Pack.stamp)

An archive is checked against its pinned SHA-256 before it is opened
(``gloxi.engine.download``), unpacked into a temporary folder and only then
moved into place, so a folder that exists is complete. Unpacking refuses
links, devices, absolute paths and ``..`` (the tar "data" filter) and stops
past a size limit, even though the archive's hash is already known. From a
wheel only the named files are read, by name, and nothing else is opened.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path

from gloxi.engine import EngineError, Progress, download, models_dir
from gloxi.voice.models import Pack

MARKER = ".gloxi-pack"
# Unpacked models are 1.0-1.4 times their archive; more means something is wrong.
MAX_UNPACKED_RATIO = 3


def voice_dir(env: dict[str, str] | None = None) -> Path:
    return models_dir(env) / "voice"


_FOLDER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")


def _folder(pack: Pack, base: Path) -> Path | None:
    """The pack's folder right inside ``base``; None for a name that leaves it."""
    name = pack.folder
    if not isinstance(name, str) or not _FOLDER.match(name) or ".." in name:
        return None
    return base / name


def _safe_name(name: str) -> bool:
    return isinstance(name, str) and bool(_FOLDER.match(name)) and ".." not in name


def pinned(path: Path, model) -> bool:
    """True when ``path`` is a regular file matching the pinned size and SHA-256."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size != model.size:
            os.close(fd)
            return False
        digest = hashlib.sha256()
        with os.fdopen(fd, "rb") as fh:
            while block := fh.read(1 << 20):
                digest.update(block)
    except OSError:
        return False
    return digest.hexdigest() == model.sha256


def installed(pack: Pack, base: Path) -> Path | None:
    """The pack's folder if it was installed whole from the pinned file."""
    folder = _folder(pack, base)
    if folder is None or folder.is_symlink():
        return None
    try:
        fd = os.open(folder / MARKER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 256:
            os.close(fd)
            return None
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            if fh.read(256).strip() == pack.stamp:
                return folder
    except (OSError, UnicodeDecodeError):
        return None
    return None


def missing(packs: tuple[Pack, ...], base: Path) -> tuple[Pack, ...]:
    return tuple(p for p in packs if installed(p, base) is None)


def install(
    pack: Pack,
    base: Path,
    *,
    progress: Progress = lambda done, total: None,
    cancelled: Callable[[], bool] = lambda: False,
    fetch: Callable[..., Path] = download,
) -> Path:
    """Download ``pack`` (resuming), verify it and put it in place.

    Every file ``fetch`` returns is checked against its pinned size and SHA-256
    here too, whatever fetched it: the marker says the pack is the pinned one.
    """
    found = installed(pack, base)
    if found is not None:
        return found
    folder = _folder(pack, base)
    if folder is None:
        raise EngineError(f"the voice model has a bad folder name: {pack.folder!r}")
    paths = _fetch_files(pack, base / ".downloads", progress, cancelled, fetch)
    tmp = base / f".{pack.folder}.unpacking"
    if tmp.is_symlink() or tmp.is_file():
        tmp.unlink(missing_ok=True)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        if pack.archive:
            unpack(paths[0], tmp, pack.folder, limit=pack.size * MAX_UNPACKED_RATIO)
        elif pack.wheel:
            take(paths[0], tmp, pack.members, limit=pack.size * MAX_UNPACKED_RATIO)
        else:
            tmp.mkdir(parents=True)
            for model, path in zip(pack.files, paths, strict=True):
                if not _safe_name(model.filename):
                    raise EngineError(f"the voice model has a bad filename: {model.filename!r}")
                if pack.more:  # moved: a copy of the speech model needs 650 MB more
                    os.replace(path, tmp / model.filename)
                else:
                    shutil.copyfile(path, tmp / model.filename)
        (tmp / MARKER).write_text(pack.stamp + "\n", encoding="utf-8")
        if folder.is_symlink() or folder.is_file():
            folder.unlink(missing_ok=True)
        else:
            shutil.rmtree(folder, ignore_errors=True)
        os.replace(tmp, folder)
    except OSError as exc:
        raise EngineError(f"the voice model could not be unpacked: {exc}") from exc
    finally:
        if tmp.is_symlink() or tmp.is_file():
            tmp.unlink(missing_ok=True)
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    for path in paths:
        path.unlink(missing_ok=True)
    return folder


def _fetch_files(
    pack: Pack,
    downloads: Path,
    progress: Progress,
    cancelled: Callable[[], bool],
    fetch: Callable[..., Path],
) -> list[Path]:
    """Every file of ``pack`` downloaded and checked; progress counts the whole pack."""
    paths = []
    before = 0
    for model in pack.files:
        # A file that was already whole when a later one failed is not fetched again.
        path = downloads / model.filename
        if not (pack.more and _safe_name(model.filename) and pinned(path, model)):

            def step(done: int, _total: int, before: int = before) -> None:
                progress(before + done, pack.size)

            path = fetch(model, downloads, progress=step, cancelled=cancelled)
            if not pinned(path, model):
                path.unlink(missing_ok=True)
                raise EngineError("the voice model is not the expected file")
        paths.append(path)
        before += model.size
        progress(before, pack.size)
    return paths


def unpack(archive: Path, dest: Path, top: str, *, limit: int) -> None:
    """Unpack the ``top/`` folder of a .tar.bz2 into ``dest`` (without ``top``)."""
    dest.mkdir(parents=True)
    total = 0
    try:
        with tarfile.open(archive, "r:bz2") as tar:
            for member in tar:
                name = member.name.removeprefix("./")
                if name == top or not name.startswith(top + "/"):
                    continue
                if not (member.isfile() or member.isdir()):
                    raise EngineError(f"unexpected entry in the voice model: {member.name}")
                total += max(member.size, 0)
                if total > limit:
                    raise EngineError("the voice model is larger than expected")
                member.name = name.removeprefix(top + "/")
                tar.extract(member, dest, filter="data")
    except (tarfile.TarError, EOFError) as exc:
        raise EngineError(f"the voice model archive is damaged: {exc}") from exc


def take(wheel: Path, dest: Path, members: tuple[str, ...], *, limit: int) -> None:
    """Copy ``members`` of a wheel (a zip) into ``dest``, each by its base name."""
    dest.mkdir(parents=True)
    total = 0
    try:
        with zipfile.ZipFile(wheel) as zf:
            for member in members:
                info = zf.getinfo(member)  # KeyError: not in the wheel
                total += info.file_size
                if total > limit:
                    raise EngineError("the voice model is larger than expected")
                name = member.rsplit("/", 1)[-1]
                with zf.open(info) as src, open(dest / name, "wb") as out:
                    copied = 0
                    while chunk := src.read(1 << 20):
                        copied += len(chunk)
                        if copied > info.file_size:  # the header lied
                            raise EngineError("the voice model is larger than expected")
                        out.write(chunk)
    except KeyError as exc:
        raise EngineError(f"the voice model lacks {exc}") from exc
    except (zipfile.BadZipFile, EOFError) as exc:
        raise EngineError(f"the voice model archive is damaged: {exc}") from exc


def remove(pack: Pack, base: Path) -> None:
    """Delete an installed pack (the "Remove voice models" button)."""
    folder = _folder(pack, base)
    if folder is None:
        return
    if folder.is_symlink():
        folder.unlink(missing_ok=True)  # the link goes, never what it points to
        return
    shutil.rmtree(folder, ignore_errors=True)
