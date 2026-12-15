#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""An enrolment bundle for Vilna: build it, sign it, verify it (D177).

A bundle is how an organisation hands a computer its settings: one tar archive,
`enroll.tar`, and next to it a signature file, `enroll.tar.sig`. The archive holds exactly four
plain files:

    manifest.toml   format = 1, bundle_version = N, org_id = "..."
    profile.toml    the device profile (version, org_id, name, role)
    policy.toml     the organisation policy, in the format of tools/vilna_policy.py (D174)
    org.key         the organisation's PUBLIC key or key fingerprint, as text

This tool only builds and checks bundles. It applies nothing to the system, starts no program, opens
no network connection and writes only the files you ask for. The whole command line is behind a
switch that is OFF by default: set the environment variable VILNA_ENROLL_BUNDLE=1 to use it.

THE SIGNATURE IS A TEMPORARY SCHEME. The Python standard library has no Ed25519, so the bundle is
signed with HMAC-SHA256 over a secret that the organisation and the computer SHARE. That is weak in
a way that matters: whoever can verify a bundle can also forge one, so every enrolled computer holds
the key that can sign for the whole organisation. A real deployment must move to a public-key
signature (Ed25519): the organisation signs with a private key it never shares, and a computer holds
only the public key (the "org.key" file is meant for exactly that). The signature file names its
algorithm ("vilna-enroll-sig 1 hmac-sha256 ..."), so a later "2 ed25519" can be told apart and the
old scheme can be refused. Until then treat this bundle as protection against accident and against
outsiders who do not hold the secret, not against an insider.

The secret comes from a file (--secret-file) or from the environment (VILNA_ENROLL_SECRET), never
from a command-line argument, which any user can read in the process list. The file must be a plain
file, owned by you, not readable by anybody else (chmod 600). `genkey` makes such a file.

verify checks, in this order, and stops at the first failure:

 1. the size of the archive (it is not read when it is larger than 1 MiB);
 2. the signature, over the whole archive, in constant time. Nothing inside the archive is read
    before this passes;
 3. the archive itself: only plain files with the four fixed names, none twice, no folders, no
    links of any kind (symbolic or hard), no devices, no sparse files, no more than 4 members, each
    file within its size limit; the archive is never "extracted" by the tarfile module, the files
    are only read into memory and written, if you ask, by this tool to a NEW folder;
 4. the content: manifest, profile, policy (checked by D174) and key, and that all three name the
    same organisation;
 5. the rollback rule: a bundle with a LOWER bundle_version than the last accepted one (--state,
    --min-version) is refused; an equal version is accepted (it is the same bundle again).

Exit codes: 0 the bundle is good; 1 the bundle is refused (or cannot be built from the inputs);
2 a wrong call, the switch is off, a file or the secret cannot be used, or tools/vilna_policy.py
(D174) is missing. THE POLICY MODULE: this tool imports tools/vilna_policy.py from its own folder
and vendors nothing. If that module is missing, build and verify REFUSE (they fail closed, with a
clear message), they never skip the policy check.

A bundle is built the same way from the same inputs, byte for byte (fixed order, times and owners),
so two builds can be compared.
"""

from __future__ import annotations

import argparse
import gettext
import hashlib
import hmac
import io
import json
import os
import re
import secrets as _secrets
import stat
import sys
import tarfile
import tomllib
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field

try:  # D174; the same folder once it is merged. Not vendored.
    import vilna_policy
except ImportError:
    vilna_policy = None

__all__ = [
    "ALLOWED_NAMES",
    "ENV_FLAG",
    "ENV_SECRET",
    "FORMAT_VERSION",
    "Built",
    "Bundle",
    "InputError",
    "Problem",
    "Profile",
    "Verified",
    "build_bundle",
    "enabled",
    "extract_bundle",
    "main",
    "parse_profile",
    "read_secret_file",
    "secret_problem",
    "sign",
    "verify_bundle",
]

FORMAT_VERSION = 1
ENV_FLAG = "VILNA_ENROLL_BUNDLE"
ENV_SECRET = "VILNA_ENROLL_SECRET"

MANIFEST = "manifest.toml"
PROFILE = "profile.toml"
POLICY = "policy.toml"
ORG_KEY = "org.key"
ALLOWED_NAMES = (MANIFEST, PROFILE, POLICY, ORG_KEY)  # the order inside the archive
FILE_LIMITS = {
    MANIFEST: 16 * 1024,
    PROFILE: 64 * 1024,
    POLICY: 256 * 1024,
    ORG_KEY: 8 * 1024,
}
MAX_MEMBERS = len(ALLOWED_NAMES)
MAX_TOTAL = sum(FILE_LIMITS.values())
MAX_BUNDLE = 1024 * 1024  # the archive with its padding; a real one is about 20 KiB
MAX_SIG = 512
MAX_SECRET = 4096
MIN_SECRET = 32
MIN_DISTINCT = 10  # different characters in a secret
MAX_VERSION = 2**31 - 1
MAX_STATE = 4096
MAX_NAME = 64
MAX_PROBLEMS = 20

SIG_MAGIC = "vilna-enroll-sig"
SIG_SCHEME = "1"
SIG_ALG = "hmac-sha256"
MAC_DOMAIN = (
    b"vilna-enroll-bundle-v1\0"  # the MAC never covers bytes that mean something else
)
_SIG_RE = re.compile(rf"{SIG_MAGIC} {SIG_SCHEME} {SIG_ALG} ([0-9a-f]{{64}})\n?")

ROLES = ("workstation", "laptop", "kiosk", "shared")
MANIFEST_KEYS = ("format", "bundle_version", "org_id")
PROFILE_KEYS = ("version", "org_id", "name", "role")
_PRIVATE_KEY_RE = re.compile(r"PRIVATE[\s_-]*KEY", re.IGNORECASE)
_TAR_PLAIN = (tarfile.REGTYPE, tarfile.AREGTYPE)


def _(text: str) -> str:
    return gettext.dgettext("vilna-enroll-tools", text)


class InputError(Exception):
    """A file or a secret that cannot be used at all (exit code 2)."""


class TooBigError(InputError):
    """A file larger than its limit; it was not read."""


def clean(value: object, limit: int = 120) -> str:
    """Untrusted text made safe for a terminal and a log: nothing invisible, nothing long."""
    out = []
    text = str(value)
    for ch in text[:limit]:
        cat = unicodedata.category(ch)
        if ch == "\\":
            out.append("\\\\")
        elif cat[0] in "CZ" and ch != " ":
            out.append(
                f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}"
            )
        else:
            out.append(ch)
    return "".join(out) + ("..." if len(text) > limit else "")


@dataclass(frozen=True)
class Problem:
    code: str  # signature, size, archive, path, type, limit, content, policy, rollback, ...
    message: str
    warning: bool = False


@dataclass(frozen=True)
class Profile:
    org_id: str
    name: str
    role: str
    version: int = FORMAT_VERSION


@dataclass(frozen=True)
class Bundle:
    """A bundle that passed every check. Only verify_bundle makes one."""

    org_id: str
    version: int
    files: Mapping[str, bytes]
    policy: object  # a vilna_policy.Policy
    profile: Profile


@dataclass(frozen=True)
class Verified:
    bundle: Bundle | None
    problems: tuple[Problem, ...]

    @property
    def errors(self) -> tuple[Problem, ...]:
        return tuple(p for p in self.problems if not p.warning)

    @property
    def ok(self) -> bool:
        return self.bundle is not None and not self.errors


@dataclass(frozen=True)
class Built:
    tar: bytes | None
    sig: str | None
    problems: tuple[Problem, ...]
    bundle: Bundle | None = field(default=None, compare=False)

    @property
    def ok(self) -> bool:
        return self.tar is not None and not any(not p.warning for p in self.problems)


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """The switch. Off unless VILNA_ENROLL_BUNDLE is 1, true, yes or on."""
    env = os.environ if environ is None else environ
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


# --- the secret -----------------------------------------------------------------------------------


def secret_problem(secret: bytes) -> str | None:
    """Why a secret cannot be used, or None. The secret itself never appears in the answer."""
    if len(secret) < MIN_SECRET:
        return _("the secret is shorter than 32 characters")
    if len(secret) > MAX_SECRET:
        return _("the secret is longer than 4096 characters")
    if any(not 0x21 <= b <= 0x7E for b in secret):
        return _("the secret must be printable ASCII without spaces")
    if len(set(secret)) < MIN_DISTINCT:
        return _("the secret is too regular: it has fewer than 10 different characters")
    return None


def _secret_from_bytes(raw: bytes) -> bytes:
    secret = raw.rstrip(b"\r\n")
    why = secret_problem(secret)
    if why:
        raise InputError(why)
    return secret


def read_secret_file(path: str) -> bytes:
    """Read the secret from a plain file that only its owner can read. Raises InputError."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise InputError(
            _("cannot open the secret file: {why}").format(why=_errno(exc))
        ) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError(_("the secret file is not a plain file"))
        if info.st_mode & 0o077:
            raise InputError(
                _("the secret file can be read by others: run chmod 600 on it")
            )
        if info.st_uid != os.geteuid():
            raise InputError(_("the secret file is not owned by you"))
        if info.st_size > MAX_SECRET + 2:
            raise InputError(_("the secret file is too large"))
        raw = os.read(fd, MAX_SECRET + 3)
    finally:
        os.close(fd)
    return _secret_from_bytes(raw)


def _secret_from_env(environ: Mapping[str, str]) -> bytes | None:
    value = environ.get(ENV_SECRET)
    if value is None:
        return None
    try:
        return _secret_from_bytes(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise InputError(
            _("the secret must be printable ASCII without spaces")
        ) from None


# --- the signature --------------------------------------------------------------------------------


def _mac(tar: bytes, secret: bytes) -> str:
    return hmac.new(secret, MAC_DOMAIN + tar, hashlib.sha256).hexdigest()


def sign(tar: bytes, secret: bytes) -> str:
    """The text of the signature file for these archive bytes. TEMPORARY: see the module text."""
    return f"{SIG_MAGIC} {SIG_SCHEME} {SIG_ALG} {_mac(tar, secret)}\n"


def _signature_problem(tar: bytes, sig: bytes | str, secret: bytes) -> Problem | None:
    if isinstance(sig, str):
        sig = sig.encode("utf-8", "replace")
    if len(sig) > MAX_SIG:
        return Problem("signature", _("the signature file is not in the expected form"))
    try:
        found = _SIG_RE.fullmatch(sig.decode("ascii"))
    except UnicodeDecodeError:
        found = None
    if found is None:
        return Problem("signature", _("the signature file is not in the expected form"))
    expected = _mac(tar, secret).encode("ascii")
    if not hmac.compare_digest(found.group(1).encode("ascii"), expected):
        return Problem(
            "signature", _("the signature does not match: the bundle is refused")
        )
    return None


# --- the small files ------------------------------------------------------------------------------


def _toml(data: bytes, where: str) -> tuple[dict | None, Problem | None]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, Problem(
            "content", _("{where} is not UTF-8 text").format(where=where)
        )
    try:
        return tomllib.loads(text), None
    except (tomllib.TOMLDecodeError, RecursionError) as exc:
        why = (
            clean(str(exc))
            if isinstance(exc, tomllib.TOMLDecodeError)
            else "nested too deep"
        )
        return None, Problem(
            "content",
            _("{where} is not valid TOML: {why}").format(where=where, why=why),
        )


def _plain_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _label_problem(text: object, what: str) -> str | None:
    if not isinstance(text, str) or not text:
        return _("{what} must be a non-empty text").format(what=what)
    if len(text) > MAX_NAME:
        return _("{what} is longer than 64 characters").format(what=what)
    if unicodedata.normalize("NFC", text) != text or text != text.strip():
        return _("{what} must be in normal form without spaces at the ends").format(
            what=what
        )
    for ch in text:
        if ch != " " and unicodedata.category(ch)[0] in "CZ":
            return _("{what} has a control, invisible or odd space character").format(
                what=what
            )
    return None


def parse_profile(data: bytes) -> tuple[Profile | None, list[Problem]]:
    """Read profile.toml: version = 1, org_id, name (a label) and role. Never raises."""
    if len(data) > FILE_LIMITS[PROFILE]:
        return None, [Problem("limit", _("profile.toml is larger than 64 KiB"))]
    doc, bad = _toml(data, PROFILE)
    if doc is None:
        return None, [bad]
    problems: list[Problem] = []
    for key in doc:
        if key not in PROFILE_KEYS:
            problems.append(
                Problem(
                    "content",
                    _("profile.toml has an unknown key: {key}").format(key=clean(key)),
                )
            )
    if doc.get("version") != FORMAT_VERSION or not _plain_int(doc.get("version")):
        problems.append(
            Problem("content", _("profile.toml: version must be the whole number 1"))
        )
    if not isinstance(doc.get("org_id"), str) or not doc.get("org_id"):
        problems.append(
            Problem("content", _("profile.toml: org_id must be a non-empty text"))
        )
    why = _label_problem(doc.get("name"), "name")
    if why:
        problems.append(Problem("content", "profile.toml: " + why))
    if doc.get("role") not in ROLES:
        problems.append(
            Problem(
                "content",
                _(
                    "profile.toml: role must be one of workstation, laptop, kiosk, shared"
                ),
            )
        )
    if problems:
        return None, problems
    return Profile(doc["org_id"], doc["name"], doc["role"]), []


def _org_key_problem(data: bytes) -> Problem | None:
    if not data or len(data) > FILE_LIMITS[ORG_KEY]:
        return Problem("limit", _("org.key must have between 1 byte and 8 KiB"))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return Problem("content", _("org.key is not UTF-8 text"))
    if any(ch not in "\n" and unicodedata.category(ch)[0] == "C" for ch in text):
        return Problem("content", _("org.key has a control or invisible character"))
    if _PRIVATE_KEY_RE.search(text):
        return Problem(
            "content",
            _("org.key looks like a private key: a bundle carries only a public key"),
        )
    if not text.strip():
        return Problem("content", _("org.key is empty"))
    return None


def _check_policy(data: bytes) -> tuple[object | None, list[Problem]]:
    """Check policy.toml with D174. Without D174 this REFUSES; it never skips the check."""
    vp = vilna_policy
    if vp is None:
        return None, [
            Problem(
                "dependency",
                _(
                    "tools/vilna_policy.py (D174) is not available, so a policy cannot be checked"
                ),
            )
        ]
    result = vp.parse_policy(data, POLICY)
    problems = []
    for item in result.problems:
        line = getattr(item, "line", None)
        where = (
            _("policy.toml, line {line}: {message}")
            if line
            else _("policy.toml: {message}")
        )
        problems.append(
            Problem(
                "policy",
                where.format(line=line, message=clean(item.message)),
                item.severity != "error",
            )
        )
    if not result.policy or any(not p.warning for p in problems):
        return None, problems
    return result.policy, problems


def _manifest_text(org_id: str, version: int) -> bytes:
    name = json.dumps(
        org_id, ensure_ascii=False
    )  # an org_id has no quote, backslash or control
    return f"format = {FORMAT_VERSION}\nbundle_version = {version}\norg_id = {name}\n".encode()


def _check_manifest(data: bytes) -> tuple[tuple[int, str] | None, list[Problem]]:
    doc, bad = _toml(data, MANIFEST)
    if doc is None:
        return None, [bad]
    problems = []
    for key in doc:
        if key not in MANIFEST_KEYS:
            problems.append(
                Problem(
                    "content",
                    _("manifest.toml has an unknown key: {key}").format(key=clean(key)),
                )
            )
    if not _plain_int(doc.get("format")) or doc.get("format") != FORMAT_VERSION:
        problems.append(
            Problem("content", _("manifest.toml: format must be the whole number 1"))
        )
    version = doc.get("bundle_version")
    if not _plain_int(version) or not 1 <= version <= MAX_VERSION:
        problems.append(
            Problem(
                "content",
                _(
                    "manifest.toml: bundle_version must be a whole number from 1 to 2147483647"
                ),
            )
        )
    if not isinstance(doc.get("org_id"), str) or not doc.get("org_id"):
        problems.append(
            Problem("content", _("manifest.toml: org_id must be a non-empty text"))
        )
    if problems:
        return None, problems
    return (version, doc["org_id"]), []


# --- building -------------------------------------------------------------------------------------


def _make_tar(files: Mapping[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in ALLOWED_NAMES:
            info = tarfile.TarInfo(name)
            info.size = len(files[name])
            info.mode = 0o600
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.type = tarfile.REGTYPE
            tar.addfile(info, io.BytesIO(files[name]))
    return buf.getvalue()


def build_bundle(
    profile: bytes, policy: bytes, org_key: bytes, version: int, secret: bytes
) -> Built:
    """Check the three inputs, pack them with a manifest, sign. Never raises, never writes a file."""

    def fail(*problems: Problem) -> Built:
        return Built(None, None, tuple(problems))

    why = secret_problem(secret)
    if why:
        return fail(Problem("secret", why))
    if not _plain_int(version) or not 1 <= version <= MAX_VERSION:
        return fail(
            Problem(
                "content",
                _("the bundle version must be a whole number from 1 to 2147483647"),
            )
        )
    parsed, problems = _check_policy(policy)
    if parsed is None:
        return fail(*problems)
    org_id = parsed.org_id
    prof, prof_problems = parse_profile(profile)
    if prof is None:
        return fail(*problems, *prof_problems)
    if prof.org_id != org_id:
        return fail(
            Problem(
                "content",
                _("profile.toml and policy.toml name different organisations"),
            )
        )
    bad_key = _org_key_problem(org_key)
    if bad_key:
        return fail(bad_key)
    files = {
        MANIFEST: _manifest_text(org_id, version),
        PROFILE: profile,
        POLICY: vilna_policy.dump_policy(parsed).encode(
            "utf-8"
        ),  # one canonical way to write it
        ORG_KEY: org_key,
    }
    for name, data in files.items():
        if len(data) > FILE_LIMITS[name]:
            return fail(
                Problem("limit", _("{name} is larger than its limit").format(name=name))
            )
    tar = _make_tar(files)
    sig = sign(tar, secret)
    again = verify_bundle(tar, sig, secret)  # what we made must pass what we check
    if not again.ok:
        return fail(*again.errors)
    return Built(tar, sig, tuple(problems), again.bundle)


# --- verifying ------------------------------------------------------------------------------------


def _read_members(tar: bytes) -> tuple[dict[str, bytes] | None, Problem | None]:
    """Read the archive into memory. Nothing is extracted; the first fault stops the reading."""
    files: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(tar), mode="r:") as archive:
            for count, member in enumerate(archive, 1):
                if count > MAX_MEMBERS:
                    return None, Problem(
                        "limit", _("the archive has more than 4 files")
                    )
                name = member.name
                if (
                    member.type not in _TAR_PLAIN
                    or getattr(member, "sparse", None) is not None
                ):
                    if member.issym() or member.islnk():
                        why = _("the archive holds a link, and links are refused")
                    else:
                        why = _("the archive holds something that is not a plain file")
                    return None, Problem("type", why)
                if name not in ALLOWED_NAMES:
                    if (
                        name.startswith(("/", "\\"))
                        or ".." in name.split("/")
                        or "\\" in name
                        or "/" in name
                    ):
                        return None, Problem(
                            "path", _("a name in the archive leads out of the folder")
                        )
                    return None, Problem(
                        "path",
                        _("the archive holds a file that a bundle does not have"),
                    )
                # A name twice needs five members or one missing: both are refused anyway.
                if member.size > FILE_LIMITS[name]:
                    return None, Problem(
                        "limit", _("a file in the archive is larger than its limit")
                    )
                stream = archive.extractfile(member)
                data = stream.read(member.size + 1) if stream else b""
                if len(data) != member.size:
                    return None, Problem("archive", _("the archive is damaged"))
                files[name] = data
    except (
        tarfile.TarError,
        EOFError,
        ValueError,
        OSError,
        OverflowError,
        UnicodeError,
    ):
        return None, Problem(
            "archive", _("the archive is damaged or is not a plain tar archive")
        )
    missing = [n for n in ALLOWED_NAMES if n not in files]
    if missing:
        return None, Problem(
            "archive", _("the archive lacks a file that a bundle must have")
        )
    return files, None


def verify_bundle(
    tar: bytes,
    sig: bytes | str,
    secret: bytes,
    *,
    last_version: int | None = None,
    last_org_id: str | None = None,
) -> Verified:
    """Check a bundle in the fixed order of the module text. Never raises.

    last_version and last_org_id are the version and organisation of the last bundle this computer
    accepted, if any; a lower version is refused (rollback), and so is another organisation.
    """

    def stop(*problems: Problem) -> Verified:
        return Verified(None, tuple(problems[:MAX_PROBLEMS]))

    if len(tar) > MAX_BUNDLE:
        return stop(Problem("size", _("the archive is larger than 1 MiB")))
    why = secret_problem(secret)
    if why:
        return stop(Problem("secret", why))
    bad_sig = _signature_problem(tar, sig, secret)  # 2: before anything is read
    if bad_sig:
        return stop(bad_sig)
    files, bad = _read_members(tar)  # 3
    if files is None:
        return stop(bad)
    found: list[Problem] = []  # 4
    meta, more = _check_manifest(files[MANIFEST])
    found += more
    prof, more = parse_profile(files[PROFILE])
    found += more
    policy, more = _check_policy(files[POLICY])
    found += more
    key_problem = _org_key_problem(files[ORG_KEY])
    if key_problem:
        found.append(key_problem)
    if any(p.code == "dependency" for p in found):
        return stop(*[p for p in found if p.code == "dependency"])
    if (
        any(not p.warning for p in found)
        or meta is None
        or prof is None
        or policy is None
    ):
        return stop(*found)
    version, org_id = meta
    if not (org_id == prof.org_id == policy.org_id):
        return stop(
            *found,
            Problem(
                "content",
                _("manifest, profile and policy name different organisations"),
            ),
        )
    if last_org_id is not None and last_org_id != org_id:  # 5
        return stop(
            *found,
            Problem(
                "rollback",
                _("the bundle is for another organisation than the last one accepted"),
            ),
        )
    if last_version is not None and version < last_version:
        return stop(
            *found,
            Problem(
                "rollback",
                _(
                    "the bundle is older than the last one accepted: a rollback is refused"
                ),
            ),
        )
    bundle = Bundle(org_id, version, dict(files), policy, prof)
    return Verified(bundle, tuple(found[:MAX_PROBLEMS]))


# --- extracting -----------------------------------------------------------------------------------


def extract_bundle(bundle: Bundle, dest: str) -> list[str]:
    """Write the four files of a verified bundle into the NEW folder dest (mode 0700, files 0600).

    The folder must not exist. Only the four fixed names are ever written, each created with
    O_EXCL | O_NOFOLLOW relative to the folder, so nothing can leave it. If a write fails, what was
    written is removed again. Raises InputError.
    """
    names = list(bundle.files)
    for name in names:
        if (
            name not in ALLOWED_NAMES
            or "/" in name
            or "\\" in name
            or name in (".", "..")
        ):
            raise InputError(_("a file name leads out of the folder"))
    try:
        os.mkdir(dest, 0o700)
    except OSError as exc:
        raise InputError(
            _("cannot create the folder: {why}").format(why=_errno(exc))
        ) from None
    written: list[str] = []
    dir_fd = -1
    try:
        dir_fd = os.open(
            dest, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        for name in names:
            fd = os.open(name, flags, 0o600, dir_fd=dir_fd)
            written.append(name)
            with os.fdopen(fd, "wb") as handle:
                handle.write(bundle.files[name])
    except OSError as exc:
        for name in written:
            try:
                os.unlink(name, dir_fd=dir_fd)
            except OSError:
                pass
        if dir_fd >= 0:
            os.close(dir_fd)
            dir_fd = -1
        try:
            os.rmdir(dest)
        except OSError:
            pass
        raise InputError(
            _("cannot write the files: {why}").format(why=_errno(exc))
        ) from None
    finally:
        if dir_fd >= 0:
            os.close(dir_fd)
    return names


# --- files for the command line -------------------------------------------------------------------


def _errno(exc: OSError) -> str:
    return clean(os.strerror(exc.errno)) if exc.errno else "error"


def read_file(path: str, limit: int) -> bytes:
    """A plain file of at most limit bytes: not a link, not a device, not a pipe."""
    shown = clean(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise InputError(
            _("cannot open {path}: {why}").format(path=shown, why=_errno(exc))
        ) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError(_("{path} is not a plain file").format(path=shown))
        if info.st_size > limit:
            raise TooBigError(
                _("{path} is larger than its limit of {limit} bytes").format(
                    path=shown, limit=limit
                )
            )
        chunks, left = [], limit + 1
        while left > 0:
            chunk = os.read(fd, min(65536, left))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {why}").format(path=shown, why=_errno(exc))
        ) from None
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > limit:
        raise TooBigError(
            _("{path} is larger than its limit of {limit} bytes").format(
                path=shown, limit=limit
            )
        )
    return data


def _create(path: str, data: bytes) -> None:
    """Create a new file, mode 0600; never overwrite, never follow a link."""
    try:
        fd = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
        )
    except OSError as exc:
        raise InputError(
            _("cannot create {path}: {why}").format(path=clean(path), why=_errno(exc))
        ) from None
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _read_state(path: str) -> tuple[str, int]:
    doc, bad = _json(read_file(path, MAX_STATE))
    if bad or not isinstance(doc, dict) or set(doc) != {"org_id", "bundle_version"}:
        raise InputError(
            _("the state file must be JSON with org_id and bundle_version only")
        )
    org, version = doc["org_id"], doc["bundle_version"]
    if (
        not isinstance(org, str)
        or not org
        or not _plain_int(version)
        or not 1 <= version <= MAX_VERSION
    ):
        raise InputError(_("the state file has a wrong org_id or bundle_version"))
    return org, version


def _json(data: bytes) -> tuple[object, bool]:
    try:
        return json.loads(data.decode("utf-8")), False
    except (ValueError, RecursionError):
        return None, True


# --- the command line -----------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vilna_enroll_bundle.py",
        allow_abbrev=False,
        description=_(
            "Build and verify a Vilna enrolment bundle. Switched off unless VILNA_ENROLL_BUNDLE=1. "
            "The secret is read from --secret-file or from VILNA_ENROLL_SECRET, never from an argument."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser(
        "genkey",
        allow_abbrev=False,
        help=_("make a new random secret file (mode 0600)"),
    )
    gen.add_argument("--out", required=True, metavar="FILE")
    build = sub.add_parser(
        "build", allow_abbrev=False, help=_("pack and sign a bundle")
    )
    build.add_argument("--profile", required=True, metavar="FILE")
    build.add_argument("--policy", required=True, metavar="FILE")
    build.add_argument("--org-key", required=True, metavar="FILE")
    build.add_argument("--bundle-version", required=True, type=int, metavar="N")
    build.add_argument(
        "--out",
        required=True,
        metavar="ENROLL.TAR",
        help=_("also writes ENROLL.TAR.sig"),
    )
    build.add_argument("--secret-file", metavar="FILE")
    verify = sub.add_parser("verify", allow_abbrev=False, help=_("check a bundle"))
    verify.add_argument("bundle", metavar="ENROLL.TAR")
    verify.add_argument(
        "--sig", metavar="FILE", help=_("default: the bundle name plus .sig")
    )
    verify.add_argument("--secret-file", metavar="FILE")
    verify.add_argument(
        "--min-version", type=int, metavar="N", help=_("refuse a bundle older than N")
    )
    verify.add_argument(
        "--state", metavar="FILE", help=_("JSON of the last accepted bundle; only read")
    )
    verify.add_argument(
        "--extract", metavar="NEWDIR", help=_("write the files into this new folder")
    )
    verify.add_argument(
        "--json", action="store_true", help=_("print the result as JSON")
    )
    return parser


def _get_secret(path: str | None, environ: Mapping[str, str]) -> bytes:
    if path:
        return read_secret_file(path)
    found = _secret_from_env(environ)
    if found is None:
        raise InputError(
            _(
                "no secret: use --secret-file FILE or the environment variable VILNA_ENROLL_SECRET"
            )
        )
    return found


def _show(problems, stream) -> None:
    for item in problems:
        print(("warning: " if item.warning else "error: ") + item.message, file=stream)


def _exit_for(problems) -> int:
    return 2 if any(p.code in ("dependency", "secret") for p in problems) else 1


def _cmd_genkey(args) -> int:
    _create(args.out, (_secrets.token_hex(32) + "\n").encode("ascii"))
    print(
        _(
            "A new secret was written to {path}. Share it only over a channel you trust."
        ).format(path=clean(args.out))
    )
    return 0


def _cmd_build(args, environ) -> int:
    secret = _get_secret(args.secret_file, environ)
    built = build_bundle(
        read_file(args.profile, FILE_LIMITS[PROFILE]),
        read_file(args.policy, FILE_LIMITS[POLICY]),
        read_file(args.org_key, FILE_LIMITS[ORG_KEY]),
        args.bundle_version,
        secret,
    )
    _show(built.problems, sys.stderr)
    if not built.ok:
        return _exit_for(built.problems)
    _create(args.out, built.tar)
    try:
        _create(args.out + ".sig", built.sig.encode("ascii"))
    except InputError:
        os.unlink(args.out)  # the file we have just made
        raise
    print(
        _("{path}: built, organisation {org}, version {version}").format(
            path=clean(args.out),
            org=clean(built.bundle.org_id),
            version=built.bundle.version,
        )
    )
    return 0


def _cmd_verify(args, environ) -> int:
    secret = _get_secret(args.secret_file, environ)
    last_org = last_version = None
    if args.state:
        last_org, last_version = _read_state(args.state)
    if args.min_version is not None:
        if not 1 <= args.min_version <= MAX_VERSION:
            raise InputError(
                _("--min-version must be a whole number from 1 to 2147483647")
            )
        last_version = max(args.min_version, last_version or 0)
    sig = read_file(args.sig or args.bundle + ".sig", MAX_SIG)
    try:
        tar = read_file(args.bundle, MAX_BUNDLE)
        result = verify_bundle(
            tar, sig, secret, last_version=last_version, last_org_id=last_org
        )
    except TooBigError:
        result = Verified(
            None, (Problem("size", _("the archive is larger than 1 MiB")),)
        )
    if args.json:
        print(
            json.dumps(
                {
                    "ok": result.ok,
                    "org_id": result.bundle.org_id if result.bundle else None,
                    "bundle_version": result.bundle.version if result.bundle else None,
                    "problems": [
                        {"code": p.code, "message": p.message, "warning": p.warning}
                        for p in result.problems
                    ],
                },
                ensure_ascii=True,
                sort_keys=True,
            )
        )
    else:
        _show(result.problems, sys.stderr)
    if not result.ok:
        return _exit_for(result.errors)
    bundle = result.bundle
    if args.extract:
        extract_bundle(bundle, args.extract)
    if not args.json:
        print(_("{path}: ok").format(path=clean(args.bundle)))
        print(_("organisation: {org}").format(org=clean(bundle.org_id)))
        print(_("bundle version: {version}").format(version=bundle.version))
        print(_("policies: {count}").format(count=len(bundle.policy.items)))
    return 0


def main(
    argv: list[str] | None = None, environ: Mapping[str, str] | None = None
) -> int:
    env = os.environ if environ is None else environ
    for arg in sys.argv[1:] if argv is None else argv:
        if re.match(r"--sec", arg) and not re.match(r"--secret-file(=|$)", arg):
            print(
                _(
                    "error: the secret is never given as an argument: use --secret-file or VILNA_ENROLL_SECRET"
                ),
                file=sys.stderr,
            )
            return 2
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 2
    if not enabled(env):
        print(
            _(
                "Enrolment bundles are switched off. Set VILNA_ENROLL_BUNDLE=1 to use this tool."
            ),
            file=sys.stderr,
        )
        return 2
    try:
        if args.command == "genkey":
            return _cmd_genkey(args)
        if args.command == "build":
            return _cmd_build(args, env)
        return _cmd_verify(args, env)
    except InputError as exc:
        print(_("error: {why}").format(why=exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
