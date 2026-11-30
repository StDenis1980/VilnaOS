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

import gzip
import hashlib
import io
import lzma
import os
import re
import shutil
import subprocess
import tarfile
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

    @property
    def title(self) -> str:
        """What the person reads as the program's name."""
        return self.fields.get("X-Display-Name") or self.name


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
        if key in out:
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


def read(path: str | os.PathLike[str]) -> Package:
    """The control fields of the .deb at ``path``."""
    try:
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
        if not fh.read(min(size, 16)).startswith(b"2."):
            raise DebError(N_("This package has a format Vilna does not know."))
        control = [m for m in members if m[0].startswith("control.tar")]
        if len(control) != 1 or not any(m[0].startswith("data.tar") for m in members):
            raise DebError(N_("The package file is damaged."))
        name, start, size = control[0]
        if size > MAX_CONTROL_ARCHIVE:
            raise DebError(N_("The package file is damaged."))
        fh.seek(start)
        raw = _decompress(name, fh.read(size))

    control_text: str | None = None
    scripts: list[str] = []
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            for member in tar:
                base = member.name.removeprefix("./")
                if not member.isfile() or "/" in base:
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
    if not PACKAGE_NAME.match(name) or not version or not arch or len(name) > 128:
        raise DebError(N_("The package description is damaged."))
    summary, description = _description(fields.get("Description", ""))
    return Package(
        name=name,
        version=version,
        architecture=arch,
        summary=summary,
        description=description,
        maintainer=fields.get("Maintainer", ""),
        homepage=fields.get("Homepage", ""),
        section=fields.get("Section", ""),
        installed_size_kib=_int(fields.get("Installed-Size", "")),
        depends=fields.get("Depends", ""),
        pre_depends=fields.get("Pre-Depends", ""),
        essential=fields.get("Essential", "").lower() == "yes",
        scripts=tuple(sorted(scripts)),
        fields=fields,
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
