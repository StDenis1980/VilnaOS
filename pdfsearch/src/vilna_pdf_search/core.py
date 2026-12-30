# SPDX-License-Identifier: GPL-3.0-or-later
"""Which files go together, where the result goes, and running the recognition.

The originals are only read: they are copied into a private temporary folder,
the result is made there and then written under a new name that did not exist.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from vilna_pdf_search.i18n import N_, _, languages

PICTURES = (".jpg", ".jpeg", ".png", ".tif", ".tiff")
MAX_BYTES = 500 * 1024 * 1024
TIMEOUT = 30 * 60

# The languages of Vilna (ADR 0009): own name → the Tesseract data.
# Ukrainian letters often carry Latin words and numbers, hence "+eng".
DOCUMENT_LANGUAGES: dict[str, tuple[str, str]] = {
    "uk": ("Українська", "ukr+eng"),
    "en": ("English", "eng"),
    "es": ("Español", "spa"),
    "pl": ("Polski", "pol"),
    "de": ("Deutsch", "deu"),
    "fr": ("Français", "fra"),
    "it": ("Italiano", "ita"),
    "ro": ("Română", "ron"),
    "cs": ("Čeština", "ces"),
    "lt": ("Lietuvių", "lit"),
    "ca": ("Català", "cat"),
    "gl": ("Galego", "glg"),
    "eu": ("Euskara", "eus"),
    "pt": ("Português", "por"),
}

ERRORS = {
    "type": N_("This file is not a PDF or a JPEG, PNG or TIFF picture."),
    "size": N_("The file is too large."),
    "input": N_("The file could not be read. It may be damaged."),
    "encrypted": N_("The PDF is protected by a password."),
    "signed": N_(
        "The PDF has a digital signature, which recognition would break. It was left as it is."
    ),
    "missing": N_("A program or the data for this language is not installed."),
    "write": N_("The new file could not be saved."),
    "time": N_("Recognition took too long and was stopped."),
    "failed": N_("Recognition failed."),
}


class Failed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

    def message(self) -> str:
        return _(ERRORS[self.code])


@dataclass(frozen=True)
class Result:
    path: Path
    pages: int
    blank: int

    def warning(self) -> str:
        if self.blank == 0:
            return ""
        if self.blank >= self.pages:
            return _(
                "No text was recognised, so search will not work in this file. "
                "Try another language or a sharper picture."
            )
        return _("No text was recognised on {blank} of {pages} pages.").format(
            blank=self.blank, pages=self.pages
        )


def default_language(codes: list[str] | None = None) -> str:
    for code in languages() if codes is None else codes:
        base = code.partition("@")[0].partition("_")[0]
        if base in DOCUMENT_LANGUAGES:
            return base
    return "en"


def documents(files: list[Path]) -> list[list[Path]]:
    """Each PDF is a document of its own; the pictures together are one, sorted by name."""
    pdfs, pictures = [], []
    for path in files:
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            pdfs.append([path])
        elif suffix in PICTURES:
            pictures.append(path)
        else:
            raise Failed("type")
    if pictures:
        pdfs.append(sorted(pictures, key=_natural))
    return pdfs


def _natural(path: Path) -> list:
    """ "page 2" before "page 10"."""
    name, parts, digits = path.name.casefold(), [], ""
    for char in name + "\0":
        if char.isdecimal():
            digits += char
            continue
        if digits:
            parts.append((0, int(digits), ""))
            digits = ""
        parts.append((1, 0, char))
    return parts


def save_new(made: Path, original: Path, fallback: Path | None = None) -> Path:
    """Write ``made`` next to the original (or into ``fallback``) under a free name."""
    mark = _("searchable")
    fallback = fallback or Path.home()
    for folder in (original.parent, fallback):
        for number in range(1, 1000):
            extra = "" if number == 1 else f" {number}"
            tail = f" ({mark}){extra}.pdf"
            stem = original.stem.encode()[: 250 - len(tail.encode())].decode(errors="ignore")
            target = folder / (stem + tail)
            try:
                handle = open(target, "xb")  # noqa: SIM115 - closed below
            except FileExistsError:
                continue
            except OSError:
                break  # a read-only folder: try the next one
            try:
                with handle, made.open("rb") as source:
                    shutil.copyfileobj(source, handle)
            except OSError as error:
                target.unlink(missing_ok=True)
                raise Failed("write") from error
            return target
    raise Failed("write")


def documents_folder() -> Path:
    try:
        done = subprocess.run(
            ["xdg-user-dir", "DOCUMENTS"], capture_output=True, text=True, timeout=10
        )
        folder = Path(done.stdout.strip())
        if done.returncode == 0 and folder.is_dir():
            return folder
    except (OSError, subprocess.TimeoutExpired):
        pass
    return Path.home()


class Job:
    """One document; ``cancel()`` may be called from another thread."""

    def __init__(self, files: list[Path], language: str) -> None:
        self.files = files
        self.tesseract = DOCUMENT_LANGUAGES[language][1]
        self.process: subprocess.Popen | None = None
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True
        self._kill()

    def _kill(self) -> None:
        if self.process is not None and self.process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGKILL)

    def run(self) -> Result | None:
        """The new file, or None after ``cancel()``."""
        # In the cache, not in /tmp, which is memory on Vilna.
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="vilna-pdf-search-", dir=cache) as name:
            tmp = Path(name)
            copies = []
            for number, path in enumerate(self.files):
                try:
                    if not path.is_file():
                        raise Failed("input")
                    if path.stat().st_size > MAX_BYTES:
                        raise Failed("size")
                    copy = tmp / f"in-{number:04}{path.suffix.lower()}"
                    shutil.copyfile(path, copy)
                except OSError as error:
                    raise Failed("input") from error
                copies.append(str(copy))
            answer = self._worker(tmp, copies)
            if self.cancelled:
                return None
            if not answer.get("ok"):
                code = answer.get("error")
                raise Failed(code if code in ERRORS else "failed")
            path = save_new(tmp / "out.pdf", self.files[0], documents_folder())
            return Result(path, answer["pages"], answer["blank"])

    def _worker(self, tmp: Path, inputs: list[str]) -> dict:
        python = sys.executable
        command = [python, "-m", "vilna_pdf_search.confine", str(tmp)]
        command += [python, "-m", "vilna_pdf_search.worker", str(tmp / "out.pdf")]
        command += [self.tesseract, *inputs]
        package = str(Path(__file__).resolve().parent.parent)
        env = dict(os.environ, TMPDIR=str(tmp), HOME=str(tmp), PYTHONPATH=package)
        # The recognition has nothing to say to the session.
        for name in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "DISPLAY"):
            env.pop(name, None)
        self.process = subprocess.Popen(
            command,
            cwd=tmp,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        if self.cancelled:
            self._kill()
        try:
            out = self.process.communicate(timeout=TIMEOUT)[0]
        except subprocess.TimeoutExpired as error:
            self._kill()
            self.process.wait()
            raise Failed("time") from error
        try:
            return json.loads(out.decode().strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"ok": False, "error": "failed"}
