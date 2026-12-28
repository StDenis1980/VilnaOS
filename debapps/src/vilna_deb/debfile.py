# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading a Debian package (.deb) without dpkg: its control fields.

A .deb is an ``ar`` archive with three members: ``debian-binary`` ("2.0"),
``control.tar[.gz|.xz|.zst]`` and ``data.tar[...]``. Only the control
archive is read here, and from it only the ``control`` file and the names
of the maintainer scripts. The file comes from anywhere (a download), so
every size is checked before anything is read into memory and every error
is a :class:`DebError` with a sentence for the person, never a crash.

Ubuntu builds its packages with zstd, which Python 3.11-3.13 cannot read:
then the ``zstd`` program decompresses (Vilna has it); Python 3.14's
``compression.zstd`` is used when it exists.
"""

from __future__ import annotations

import bz2
import contextlib
import gzip
import hashlib
import io
import lzma
import os
import re
import shutil
import stat
import subprocess
import tarfile
import threading
import unicodedata
import zlib
from dataclasses import dataclass, field

from vilna_deb.i18n import N_

AR_MAGIC = b"!<arch>\n"
AR_HEADER = 60
# Bigger control archives do not exist in practice (Debian's biggest are a
# few hundred KiB); anything above is refused, not read.
MAX_CONTROL_ARCHIVE = 8 * 1024 * 1024
MAX_CONTROL_FILE = 1024 * 1024
# A package bigger than this is not something a person double-clicks.
MAX_PACKAGE = 16 * 1024 * 1024 * 1024
MAX_MEMBERS = 16

SCRIPTS = ("preinst", "postinst", "prerm", "postrm", "config")

# dpkg's names for the machine (uname -m → Debian architecture).
DEBIAN_ARCH = {
    "x86_64": "amd64",
    "aarch64": "arm64",
    "armv7l": "armhf",
    "i686": "i386",
    "ppc64le": "ppc64el",
    "s390x": "s390x",
    "riscv64": "riscv64",
}

PACKAGE_NAME = re.compile(r"^[a-z0-9][a-z0-9+.-]+$")
# Debian Policy 5.6.12: [epoch:]upstream[-revision], letters, digits and . + ~ - :
VERSION = re.compile(r"^(?:[0-9]+:)?[0-9][A-Za-z0-9.+~:-]*$")
ARCHITECTURE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# Where a package must never put a file or point a link: the folders that
# the container shares with Vilna (the person's home and the host itself).
SHARED_PREFIXES = ("home/", "var/home/", "root/", "run/host/", "mnt/", "media/", "tmp/")
MAX_DATA_MEMBERS = 500_000


class DebError(Exception):
    """The file is not a package Vilna can read. ``message`` is an English
    msgid with ``{placeholders}``, translated where it is shown."""

    def __init__(self, message: str, **args: object) -> None:
        super().__init__(message.format(**args) if args else message)
        self.msgid = message
        self.args_ = args


@dataclass(frozen=True)
class Package:
    name: str
    version: str
    architecture: str
    summary: str  # first line of Description
    description: str  # the rest, as plain text
    maintainer: str
    homepage: str
    section: str
    installed_size_kib: int | None
    depends: str
    pre_depends: str
    essential: bool
    scripts: tuple[str, ...]  # maintainer scripts the package has
    fields: dict[str, str] = field(default_factory=dict)
    setuid: tuple[str, ...] = ()  # files that run with their owner's rights

    @property
    def title(self) -> str:
        """What the person reads as the program's name."""
        return _plain(self.fields.get("X-Display-Name", "")) or self.name


def _ar_members(fh: io.BufferedReader, total: int):
    """(name, offset, size) of every member, checking the archive's frame."""
    if fh.read(len(AR_MAGIC)) != AR_MAGIC:
        raise DebError(N_("This file is not a Debian package."))
    pos = len(AR_MAGIC)
    count = 0
    while pos < total:
        header = fh.read(AR_HEADER)
        if len(header) == 0:
            break
        if len(header) != AR_HEADER or header[58:60] != b"`\n":
            raise DebError(N_("The package file is damaged."))
        name = header[0:16].decode("ascii", "replace").strip().rstrip("/")
        try:
            size = int(header[48:58].decode("ascii").strip())
        except ValueError:
            raise DebError(N_("The package file is damaged.")) from None
        start = pos + AR_HEADER
        if size < 0 or start + size > total:
            raise DebError(N_("The package file is damaged."))
        yield name, start, size
        count += 1
        if count > MAX_MEMBERS:
            raise DebError(N_("The package file is damaged."))
        pos = start + size + (size & 1)  # members are padded to even offsets
        fh.seek(pos)


def _zstd(data: bytes, limit: int) -> bytes:
    try:
        from compression import zstd  # type: ignore[import-not-found]  # Python 3.14+

        return zstd.decompress(data)[: limit + 1]
    except ImportError:
        pass
    program = shutil.which("zstd")
    if program is None:
        raise DebError(N_("This package is packed with zstd, and the zstd program is missing."))
    try:
        done = subprocess.run(
            [program, "-dcq"], input=data, capture_output=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        raise DebError(N_("The package file is damaged.")) from None
    if done.returncode != 0:
        raise DebError(N_("The package file is damaged."))
    return done.stdout[: limit + 1]


def _decompress(name: str, data: bytes) -> bytes:
    """The control tar archive, unpacked; never more than the limit."""
    limit = MAX_CONTROL_ARCHIVE * 4
    try:
        if name == "control.tar":
            out = data
        elif name == "control.tar.gz":
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as g:
                out = g.read(limit + 1)
        elif name == "control.tar.xz":
            d = lzma.LZMADecompressor()
            out = d.decompress(data, max_length=limit + 1)
        elif name == "control.tar.zst":
            out = _zstd(data, limit)
        else:
            raise DebError(
                N_("This package uses a packing Vilna does not know: {name}."), name=name
            )
    except (OSError, EOFError, lzma.LZMAError, zlib.error):
        raise DebError(N_("The package file is damaged.")) from None
    if len(out) > limit:
        raise DebError(N_("The package file is damaged."))
    return out


_BINARY_VERSION = re.compile(rb"2\.[0-9]+\n")


def _plain(text: str) -> str:
    """Text of a package without control, direction-changing or invisible characters."""
    return "".join(
        ch
        for ch in text
        if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn")
    )


def parse_control(text: str) -> dict[str, str]:
    """RFC 822-style fields of a Debian control file; continuation lines join
    the field before them with a newline, as dpkg keeps them."""
    out: dict[str, str] = {}
    key: str | None = None
    for line in text.splitlines():
        if not line.strip():
            if out:
                break  # only the first paragraph (a binary package has one)
            continue
        if line[0] in " \t":
            if key is None:
                raise DebError(N_("The package description is damaged."))
            out[key] += "\n" + line[1:]
            continue
        name, sep, value = line.partition(":")
        if not sep or not name or " " in name:
            raise DebError(N_("The package description is damaged."))
        key = name.strip()
        # Field names are case-insensitive, as for dpkg.
        if any(seen.lower() == key.lower() for seen in out):
            raise DebError(N_("The package description is damaged."))
        out[key] = value.strip()
    return out


def _description(raw: str) -> tuple[str, str]:
    first, _, rest = raw.partition("\n")
    lines = []
    for line in rest.splitlines():
        line = line.strip()
        lines.append("" if line == "." else line)
    return first.strip(), "\n".join(lines).strip()


def _int(value: str) -> int | None:
    try:
        n = int(value)
    except ValueError:
        return None
    return n if n >= 0 else None


class _Slice(io.RawIOBase):
    """``size`` bytes of ``fh`` from ``start``, read without loading them all."""

    def __init__(self, fh: io.BufferedReader, start: int, size: int) -> None:
        self._fh, self._left = fh, size
        fh.seek(start)

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:  # type: ignore[no-untyped-def]
        if self._left <= 0:
            return 0
        data = self._fh.read(min(len(buffer), self._left))
        buffer[: len(data)] = data
        self._left -= len(data)
        return len(data)


def _inside(name: str) -> str | None:
    """The member's path inside the package's root, None when it leaves it."""
    if name.startswith("/") or "\x00" in name:
        return None
    parts: list[str] = []
    for part in name.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            # ".." is fine while it stays inside the root (../a from b/c is b/a).
            if not parts:
                return None
            parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


# /proc/<pid>/root is the root of the container: a link through it reaches the
# same folders as an absolute link, including the home shared with Vilna.
_PROC_ROOT = re.compile(r"^/proc/(?:self|thread-self|[0-9]+)/root(?=/|$)")


def _unwrap_proc(target: str) -> str:
    while True:
        shorter = _PROC_ROOT.sub("", target, count=1)
        if shorter == target:
            return target or "/"
        target = shorter or "/"


def _shared(path: str) -> bool:
    return any((path + "/").startswith(prefix) for prefix in SHARED_PREFIXES)


def _link_target(member: tarfile.TarInfo, path: str) -> str | None:
    """Where a link points, inside the root; None when it points outside it."""
    target = member.linkname
    if member.islnk():
        return _inside(target)
    if target.startswith("/"):
        target = _unwrap_proc(target)
        if target.startswith("/"):
            return _inside(target.lstrip("/"))
    base = path.rsplit("/", 1)[0] if "/" in path else ""
    return _inside(f"{base}/{target}" if base else target)


def _data_stream(name: str, raw: io.BufferedReader):  # type: ignore[no-untyped-def]
    """A readable stream of the data tar archive."""
    if name == "data.tar":
        return raw, None
    if name == "data.tar.gz":
        return gzip.GzipFile(fileobj=raw), None
    if name == "data.tar.xz":
        return lzma.LZMAFile(raw), None
    if name == "data.tar.bz2":
        return bz2.BZ2File(raw), None
    if name == "data.tar.zst":
        try:
            from compression import zstd  # type: ignore[import-not-found]  # Python 3.14+

            return zstd.ZstdFile(raw), None
        except ImportError:
            pass
        program = shutil.which("zstd")
        if program is None:
            raise DebError(N_("This package is packed with zstd, and the zstd program is missing."))
        proc = subprocess.Popen(  # noqa: S603 - a fixed program, the data on stdin
            [program, "-dcq"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )

        def feed() -> None:
            try:
                for chunk in iter(lambda: raw.read(1024 * 1024), b""):
                    proc.stdin.write(chunk)  # type: ignore[union-attr]
            except OSError:
                pass
            finally:
                with contextlib.suppress(OSError):
                    proc.stdin.close()  # type: ignore[union-attr]

        threading.Thread(target=feed, daemon=True).start()
        return proc.stdout, proc
    raise DebError(N_("This package uses a packing Vilna does not know: {name}."), name=name)


def _check_data(fh: io.BufferedReader, name: str, start: int, size: int) -> tuple[str, ...]:
    """Read the file list of the data archive; refuse a package whose files
    or links leave its root or reach the folders shared with Vilna.
    Returns the files that are setuid or setgid."""
    if size == 0:
        return ()
    stream, proc = _data_stream(name, io.BufferedReader(_Slice(fh, start, size)))
    setuid: list[str] = []
    try:
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for count, member in enumerate(tar):
                if count >= MAX_DATA_MEMBERS:
                    raise DebError(N_("The package file is damaged."))
                path = _inside(member.name)
                if path is None or _shared(path):
                    raise DebError(N_("The package puts files outside its own folders."))
                if member.issym() or member.islnk():
                    target = _link_target(member, path)
                    if target is None or _shared(target):
                        raise DebError(N_("The package puts files outside its own folders."))
                elif not (member.isfile() or member.isdir()):
                    raise DebError(N_("The package puts files outside its own folders."))
                if member.isfile() and member.mode & 0o6000:
                    setuid.append("/" + _plain(path))
        # Read to the end, so a broken gzip/xz/bz2 checksum or footer is found.
        while stream.read(1024 * 1024):
            pass
    except (tarfile.TarError, OSError, EOFError, zlib.error, lzma.LZMAError, ValueError):
        raise DebError(N_("The package file is damaged.")) from None
    finally:
        if proc is not None:
            proc.kill()
            proc.wait()
    return tuple(sorted(setuid))


def read(path: str | os.PathLike[str]) -> Package:
    """The control fields of the .deb at ``path``."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            # A FIFO opened for reading would wait for a writer forever.
            raise DebError(N_("The file cannot be read."))
        total = os.path.getsize(path)
        fh = open(path, "rb")  # noqa: SIM115 - closed below
    except OSError:
        raise DebError(N_("The file cannot be read.")) from None
    if total > MAX_PACKAGE:
        fh.close()
        raise DebError(N_("The package is too big."))
    with fh:
        members = list(_ar_members(fh, total))
        names = [m[0] for m in members]
        if not names or names[0] != "debian-binary":
            raise DebError(N_("This file is not a Debian package."))
        _, start, size = members[0]
        fh.seek(start)
        if not _BINARY_VERSION.match(fh.read(min(size, 16))):
            raise DebError(N_("This package has a format Vilna does not know."))
        control = [m for m in members if m[0].startswith("control.tar")]
        if len(control) != 1 or not any(m[0].startswith("data.tar") for m in members):
            raise DebError(N_("The package file is damaged."))
        name, start, size = control[0]
        if size > MAX_CONTROL_ARCHIVE:
            raise DebError(N_("The package file is damaged."))
        fh.seek(start)
        raw = _decompress(name, fh.read(size))
        data = [m for m in members if m[0].startswith("data.tar")]
        if len(data) != 1:
            raise DebError(N_("The package file is damaged."))
        setuid = _check_data(fh, *data[0])

    control_text: str | None = None
    scripts: list[str] = []
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            for member in tar:
                base = _inside(member.name)
                if base is None or "/" in base or not (member.isfile() or member.islnk()):
                    continue
                if base == "control":
                    if member.size > MAX_CONTROL_FILE:
                        raise DebError(N_("The package description is damaged."))
                    extracted = tar.extractfile(member)
                    if extracted is None:
                        raise DebError(N_("The package description is damaged."))
                    control_text = extracted.read().decode("utf-8", "replace")
                elif base in SCRIPTS:
                    scripts.append(base)
    except (tarfile.TarError, OSError, EOFError, zlib.error, lzma.LZMAError):
        raise DebError(N_("The package file is damaged.")) from None
    if control_text is None:
        raise DebError(N_("The package description is damaged."))

    fields = parse_control(control_text)
    name = fields.get("Package", "")
    version = fields.get("Version", "")
    arch = fields.get("Architecture", "")
    if (
        not PACKAGE_NAME.match(name)
        or len(name) > 128
        or not VERSION.match(version)
        or len(version) > 256
        or not ARCHITECTURE.match(arch)
    ):
        raise DebError(N_("The package description is damaged."))
    summary, description = _description(_plain(fields.get("Description", "")))
    return Package(
        name=name,
        version=version,
        architecture=arch,
        summary=summary,
        description=description,
        maintainer=_plain(fields.get("Maintainer", "")),
        homepage=_plain(fields.get("Homepage", "")),
        section=fields.get("Section", ""),
        installed_size_kib=_int(fields.get("Installed-Size", "")),
        depends=fields.get("Depends", ""),
        pre_depends=fields.get("Pre-Depends", ""),
        essential=fields.get("Essential", "").lower() == "yes",
        scripts=tuple(sorted(scripts)),
        fields=fields,
        setuid=setuid,
    )


def sha256(path: str | os.PathLike[str]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def host_architecture(machine: str | None = None) -> str:
    return DEBIAN_ARCH.get(machine or os.uname().machine, machine or os.uname().machine)


def fits_machine(pkg: Package, machine: str | None = None) -> bool:
    return pkg.architecture == "all" or pkg.architecture == host_architecture(machine)
