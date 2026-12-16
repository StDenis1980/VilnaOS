#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local compliance report of one Vilna workstation (wave 10, D175).

Runs 14 checks on the computer it is started on and prints one JSON report (or a short
text) with, for each check, `pass`, `fail` or `unknown` and the reason:

    disk_encryption   the root file system sits on LUKS (device-mapper, sysfs)
    tpm_unlock        a TPM 2.0 is there and /etc/crypttab unlocks the disk with it
    secure_boot       the firmware says Secure Boot is on (efivars)
    kernel_lockdown   the kernel is in lockdown mode "integrity" or "confidentiality"
    update_age        the last package change is not older than N days (default 30)
    screen_lock       the screen locks after at most N minutes of idleness (default 15)
    autologin         GDM does not log anybody in without a password
    firewall          firewalld runs and its default zone is not "trusted"
    selinux           SELinux is enforcing
    snapshots         the system is booted from a snapper snapshot, or snapper is set up
    vpn_profile       NetworkManager holds at least one VPN or WireGuard profile
    empty_passwords   no account has an empty password
    ssh_exposure      nothing listens for SSH on a network address
    open_ports        no TCP port listens on a network address

Each check is a function of its own (check_<id>(probe, policy)). It never touches the
computer itself: it asks a *probe* (class Probe) for the text of a file, a folder listing, a
modification time or the output of one of two allowed commands. The real probe (SystemProbe)
reads the files under a root (/ by default; --root DIR reads a mounted image or a copy) and
never needs root: what the person may not read is "unknown" with the reason "no permission",
not a guess. The tests give the checks a fake probe.

Privacy. The report holds no user names, host names, IP addresses, MAC addresses, serial
numbers, UUIDs or file paths of the computer. This is true by construction: a result holds
a fixed English sentence (a gettext key) and whole numbers (and port numbers), never a
string taken from the computer; the profile names of NetworkManager and the account names
are read, counted and dropped. machine_id is a keyed hash (HMAC-SHA256 of /etc/machine-id,
the key being the salt of --salt / --salt-file / VILNA_COMPLIANCE_SALT, or a public
constant of the tool when none is given), so the raw machine id never leaves the computer;
give your own salt so that two organisations cannot link the same computer. The salt is
never printed.

The tool sends nothing: it has no network code at all. --no-network is the default and the
only mode (--network is refused). The only thing it writes is --output, and only to a new
or ordinary file (mode 0600).

Everything read from the computer is untrusted data (a /proc file can be huge, malformed or
full of look-alike characters): files are read to a size limit (more is "unknown", never a
guess), only regular files inside the root are read, rows that do not parse are counted, a
check that fails by an exception gives "unknown" without the text of the exception.

Run:
    python3 tools/vilna_compliance.py                       # JSON on stdout
    python3 tools/vilna_compliance.py --format text --lang uk
    python3 tools/vilna_compliance.py --salt-file org.salt --max-update-age-days 14 -o r.json
    python3 tools/vilna_compliance.py --list
Exit code: 0 every check passed, 1 at least one failed, 3 none failed but at least one is
unknown, 2 wrong call.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gettext
import hashlib
import hmac
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

SCHEMA = 1
DOMAIN = "vilna-compliance"
PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
STATUSES = (PASS, FAIL, UNKNOWN)
LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
LANG = re.compile(r"^[a-z]{2,3}(?:@[a-z]{3,16})?$")

MAX_FILE = 1024 * 1024  # a config file or a proc table is far smaller; more is not trusted
MAX_PROC_LINES = 20000  # /proc/net/tcp of a very busy server; more is "unknown"
MAX_HISTORY_TAIL = 64 * 1024
MAX_DIR = 4096
MAX_DM = 512  # device-mapper devices looked at
MAX_DEPTH = 4  # LUKS under LVM under ...
MAX_PORTS = 32  # port numbers listed in the report
MAX_OUTPUT = 8 * 1024  # of a command
COMMAND_TIMEOUT = 5.0
DEFAULT_UPDATE_DAYS = 30
DEFAULT_LOCK_MINUTES = 15  # the Vilna image sets idle-delay 900 s (vilna-branding)
PUBLIC_SALT = "vilna-compliance-v1"
SALT_MIN, SALT_MAX = 8, 128

# The files and folders the checks read (all readable without root).
MOUNTINFO = "/proc/self/mountinfo"
SYS_BLOCK = "/sys/block"
CRYPTTAB = "/etc/crypttab"
TPM = "/sys/class/tpm/tpm0"
EFI = "/sys/firmware/efi"
SECURE_BOOT_VAR = EFI + "/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
LOCKDOWN = "/sys/kernel/security/lockdown"
ZYPP_HISTORY = "/var/log/zypp/history"
RPM_DBS = (
    "/usr/lib/sysimage/rpm/Packages.db",
    "/usr/lib/sysimage/rpm/rpmdb.sqlite",
    "/var/lib/rpm/Packages.db",
    "/var/lib/rpm/rpmdb.sqlite",
)
GDM_CONFIGS = ("/etc/gdm/custom.conf", "/etc/gdm3/custom.conf")
FIREWALLD_CGROUP = "/sys/fs/cgroup/system.slice/firewalld.service/cgroup.procs"
SYSTEM_SLICE = "/sys/fs/cgroup/system.slice"
FIREWALLD_UNITS = (
    "/usr/lib/systemd/system/firewalld.service",
    "/etc/systemd/system/firewalld.service",
)
FIREWALLD_CONF = "/etc/firewalld/firewalld.conf"
SELINUX_ENFORCE = "/sys/fs/selinux/enforce"
LSM_LIST = "/sys/kernel/security/lsm"
SNAPPER_CONFIGS = "/etc/snapper/configs"
ACCOUNTS, SHADOW = "/etc/passwd", "/etc/shadow"
SSHD_CONFIG, SSHD_CONFIG_D = "/etc/ssh/sshd_config", "/etc/ssh/sshd_config.d"
TCP_TABLES = ("/proc/net/tcp", "/proc/net/tcp6")
MACHINE_ID = "/etc/machine-id"
OS_RELEASE = "/etc/os-release"

# The only commands the real probe runs (the argument list is matched whole).
GSETTINGS_KEYS = (
    ("org.gnome.desktop.screensaver", "lock-enabled"),
    ("org.gnome.desktop.screensaver", "lock-delay"),
    ("org.gnome.desktop.session", "idle-delay"),
)
NMCLI = ("nmcli", "-t", "-f", "NAME,TYPE", "connection", "show")
ALLOWED_COMMANDS = frozenset(
    [("gsettings", "get", schema, key) for schema, key in GSETTINGS_KEYS] + [NMCLI]
)
PASS_ENV = ("HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XDG_DATA_DIRS")


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it (the tools of the repo do this)."""
    return text


class Translator:
    """gettext of the domain `vilna-compliance`; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        self._t: gettext.NullTranslations = gettext.translation(
            DOMAIN,
            localedir=localedir,
            languages=[lang] if lang else None,
            fallback=True,
        )

    def __call__(self, text: str) -> str:
        return self._t.gettext(text)


ENGLISH = Translator.__new__(Translator)
ENGLISH._t = gettext.NullTranslations()


# --- what the checks can ask the computer ---------------------------------------------


class ProbeError(Exception):
    """Why the probe could not answer. `kind` is one of KINDS; no path or text of the computer."""

    KINDS = ("missing", "denied", "too_big", "not_regular", "outside_root", "unavailable", "bad")

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind if kind in self.KINDS else "bad"


class Probe:
    """What a check may ask. Every method either answers or raises ProbeError."""

    def read_bytes(self, path: str, limit: int = MAX_FILE) -> bytes:
        raise NotImplementedError

    def tail_bytes(self, path: str, size: int = MAX_HISTORY_TAIL) -> bytes:
        raise NotImplementedError

    def read(self, path: str, limit: int = MAX_FILE) -> str:
        """The text of a file (invalid UTF-8 becomes U+FFFD); more than limit bytes is refused."""
        return self.read_bytes(path, limit).decode("utf-8", errors="replace")

    def tail(self, path: str, size: int = MAX_HISTORY_TAIL) -> str:
        """The last size bytes of a file as text."""
        return self.tail_bytes(path, size).decode("utf-8", errors="replace")

    def listdir(self, path: str) -> list[str]:
        raise NotImplementedError

    def mtime(self, path: str) -> float:
        raise NotImplementedError

    def run(self, argv: Sequence[str]) -> str:
        raise NotImplementedError

    def now(self) -> float:
        raise NotImplementedError

    def exists(self, path: str) -> bool:
        try:
            self.mtime(path)
        except ProbeError as e:
            return e.kind not in ("missing",)
        return True


class SystemProbe(Probe):
    """Reads the real computer (or a copy of one under `root`).

    Only regular files whose real path stays inside the root are read (a link that points
    out of a mounted image is refused, not followed); a FIFO or a device is refused; a read
    never blocks. Commands run only with root "/" and only the ones in ALLOWED_COMMANDS.
    """

    def __init__(
        self, root: str | os.PathLike[str] = "/", clock: Callable[[], float] | None = None
    ):
        self.root = os.path.realpath(os.fspath(root))
        self._clock = clock

    def _resolve(self, path: str) -> str:
        if not path.startswith("/") or "\0" in path:
            raise ProbeError("bad")
        full = os.path.realpath(self.root + path if self.root != "/" else path)
        if self.root != "/" and os.path.commonpath([self.root, full]) != self.root:
            raise ProbeError("outside_root")
        return full

    @staticmethod
    def _oserror(e: OSError) -> ProbeError:
        if isinstance(e, PermissionError):
            return ProbeError("denied")
        if isinstance(e, FileNotFoundError | NotADirectoryError):
            return ProbeError("missing")
        return ProbeError("bad")

    def _open(self, path: str) -> int:
        full = self._resolve(path)
        try:
            fd = os.open(full, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError as e:
            raise self._oserror(e) from None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ProbeError("not_regular")
        except BaseException:
            os.close(fd)
            raise
        return fd

    def read_bytes(self, path: str, limit: int = MAX_FILE) -> bytes:
        fd = self._open(path)
        try:
            chunks, total = [], 0
            while True:
                try:
                    chunk = os.read(fd, 65536)
                except OSError as e:
                    raise self._oserror(e) from None
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:  # /proc files say size 0, so the size is counted here
                    raise ProbeError("too_big")
                chunks.append(chunk)
        finally:
            os.close(fd)
        return b"".join(chunks)

    def tail_bytes(self, path: str, size: int = MAX_HISTORY_TAIL) -> bytes:
        fd = self._open(path)
        try:
            length = os.fstat(fd).st_size
            os.lseek(fd, max(0, length - size), os.SEEK_SET)
            data = os.read(fd, size)
        except OSError as e:
            raise self._oserror(e) from None
        finally:
            os.close(fd)
        return data

    def listdir(self, path: str) -> list[str]:
        full = self._resolve(path)
        try:
            with os.scandir(full) as it:
                names = []
                for entry in it:
                    names.append(entry.name)
                    if len(names) > MAX_DIR:
                        raise ProbeError("too_big")
        except OSError as e:
            raise self._oserror(e) from None
        return sorted(names)

    def mtime(self, path: str) -> float:
        full = self._resolve(path)
        try:
            return os.stat(full).st_mtime
        except OSError as e:
            raise self._oserror(e) from None

    def run(self, argv: Sequence[str]) -> str:
        key = tuple(argv)
        if key not in ALLOWED_COMMANDS or self.root != "/":
            raise ProbeError("unavailable")
        env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin"}
        env.update({k: os.environ[k] for k in PASS_ENV if k in os.environ})
        try:
            done = subprocess.run(  # noqa: S603 - a fixed list, no shell
                list(key),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=COMMAND_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            raise ProbeError("unavailable") from None
        if done.returncode != 0:
            raise ProbeError("unavailable")
        if len(done.stdout) > MAX_OUTPUT:
            raise ProbeError("too_big")
        return done.stdout.decode("utf-8", errors="replace")

    def now(self) -> float:
        return self._clock() if self._clock else dt.datetime.now(dt.UTC).timestamp()


# --- results --------------------------------------------------------------------------


@dataclass(frozen=True)
class Policy:
    """What "compliant" means. The numbers are an assumption until D174's policy sets them."""

    max_update_age_days: int = DEFAULT_UPDATE_DAYS
    max_lock_minutes: int = DEFAULT_LOCK_MINUTES


@dataclass(frozen=True)
class Result:
    """One check. `msgid` is an English sentence of this file (a gettext key); `params` hold whole
    numbers only, so no text of the computer can reach the report."""

    id: str
    status: str
    code: str
    msgid: str
    params: Mapping[str, int] = field(default_factory=dict)
    ports: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError("status")
        for value in (*self.params.values(), *self.ports):
            if type(value) is not int:  # bool and str are refused too
                raise TypeError("a result holds whole numbers only")

    def text(self, translate: Callable[[str], str] = ENGLISH) -> str:
        """The reason in a language; a catalogue with a broken placeholder gives English."""
        for message in (translate(self.msgid), self.msgid):
            try:
                return clean(message.format(**self.params))
            except (KeyError, IndexError, ValueError, AttributeError):
                continue
        return clean(self.msgid)


def clean(text: str) -> str:
    """Control, format and private-use characters become spaces (a translation is data too)."""
    return "".join(
        " " if unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" else c for c in text
    ).strip()


def ok(id_: str, code: str, msgid: str, **params: int) -> Result:
    return Result(id_, PASS, code, msgid, params)


def bad(id_: str, code: str, msgid: str, **params: int) -> Result:
    return Result(id_, FAIL, code, msgid, params)


def unknown(id_: str, code: str, msgid: str, **params: int) -> Result:
    return Result(id_, UNKNOWN, code, msgid, params)


# Why a read failed, as a sentence (the same for every check).
WHY = {
    "missing": N_("The file or folder it reads is not there."),
    "denied": N_("No permission to read it without administrator rights."),
    "too_big": N_("The data is larger than the tool trusts."),
    "not_regular": N_("It is not an ordinary file."),
    "outside_root": N_("It points outside the folder being checked."),
    "unavailable": N_("The program that answers is not available."),
    "bad": N_("It could not be read."),
}


def cannot(id_: str, error: ProbeError) -> Result:
    return unknown(id_, "unreadable_" + error.kind, WHY[error.kind])


def lines_of(text: str, limit: int = MAX_PROC_LINES) -> list[str]:
    """The lines of a text; more than `limit` of them is refused as "too_big"."""
    out = text.split("\n")
    if len(out) > limit + 1:
        raise ProbeError("too_big")
    return out


def unescape_mount(field_: str) -> str:
    """mountinfo writes space, tab, newline and backslash as \\040 \\011 \\012 \\134."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field_)


@dataclass(frozen=True)
class Mount:
    root: str
    point: str
    fstype: str
    source: str


def root_mount(probe: Probe) -> Mount:
    """The mount on / (the last one wins: a later mount hides an earlier one)."""
    found = None
    for line in lines_of(probe.read(MOUNTINFO, 4 * MAX_FILE)):
        parts = line.split(" ")
        try:
            dash = parts.index("-", 6)
        except ValueError:
            continue
        if len(parts) < dash + 3 or len(parts) < 7:
            continue
        mount = Mount(
            unescape_mount(parts[3]),
            unescape_mount(parts[4]),
            parts[dash + 1],
            unescape_mount(parts[dash + 2]),
        )
        if mount.point == "/":
            found = mount
    if found is None:
        raise ProbeError("bad")
    return found


DM = re.compile(r"^dm-[0-9]{1,6}$")
MAPPER = re.compile(r"^/dev/mapper/([A-Za-z0-9._+-]{1,128})$")
DM_NODE = re.compile(r"^/dev/(dm-[0-9]{1,6})$")
SNAPSHOT_ROOT = re.compile(r"(?:^|/)\.snapshots/[0-9]{1,9}/snapshot(?:/|$)")


def dm_of(probe: Probe, source: str) -> str | None:
    """The sysfs name (dm-N) of a /dev/mapper/NAME or /dev/dm-N source, or None."""
    if m := DM_NODE.match(source):
        return m.group(1)
    if source.startswith(("/dev/mapper/", "/dev/dm-")):
        m = MAPPER.match(source)
        if not m:
            raise ProbeError("bad")  # a name with spaces, controls or look-alike characters
        names = [n for n in probe.listdir(SYS_BLOCK) if DM.match(n)][:MAX_DM]
        for name in names:
            try:
                if probe.read(f"{SYS_BLOCK}/{name}/dm/name", 256).strip() == m.group(1):
                    return name
            except ProbeError as e:
                if e.kind not in ("missing", "bad"):
                    raise
        raise ProbeError("bad")
    return None


def is_luks(probe: Probe, dm: str, seen: set[str], depth: int = 0) -> bool:
    """Is the device LUKS, or built on LUKS (LVM on LUKS)? Loops and depth are bounded."""
    if dm in seen or depth > MAX_DEPTH:
        return False
    seen.add(dm)
    try:
        uuid = probe.read(f"{SYS_BLOCK}/{dm}/dm/uuid", 256).strip()
    except ProbeError as e:
        if e.kind in ("missing", "bad"):
            uuid = ""
        else:
            raise
    if uuid.startswith("CRYPT-LUKS"):
        return True
    try:
        slaves = [n for n in probe.listdir(f"{SYS_BLOCK}/{dm}/slaves") if DM.match(n)]
    except ProbeError as e:
        if e.kind == "missing":
            return False
        raise
    return any(is_luks(probe, s, seen, depth + 1) for s in slaves[:MAX_DM])


def check_disk_encryption(probe: Probe, policy: Policy) -> Result:
    id_ = "disk_encryption"
    try:
        mount = root_mount(probe)
        dm = dm_of(probe, mount.source)
        if dm is None:
            if mount.source.startswith("/dev/"):
                return bad(
                    id_, "not_encrypted", N_("The root file system is not on an encrypted device.")
                )
            return unknown(
                id_,
                "root_unknown",
                N_("The root file system is not on a block device the tool knows."),
            )
        if is_luks(probe, dm, set()):
            return ok(id_, "luks", N_("The root file system is on a LUKS-encrypted device."))
        return bad(id_, "not_encrypted", N_("The root file system is not on an encrypted device."))
    except ProbeError as e:
        return cannot(id_, e)


def crypttab_options(text: str) -> list[list[str]]:
    """The option lists of the crypttab lines (the fourth field)."""
    rows = []
    for line in lines_of(text):
        fields = line.split("#", 1)[0].split()
        if len(fields) >= 4:
            rows.append(fields[3].split(","))
        elif len(fields) >= 2:
            rows.append([])
    return rows


def check_tpm_unlock(probe: Probe, policy: Policy) -> Result:
    id_ = "tpm_unlock"
    try:
        try:
            major = probe.read(TPM + "/tpm_version_major", 16).strip()
        except ProbeError as e:
            if e.kind != "missing":
                raise
            if probe.exists(TPM):
                return unknown(
                    id_,
                    "tpm_version_unknown",
                    N_("A TPM is present but its version cannot be read."),
                )
            return bad(id_, "no_tpm", N_("No TPM was found."))
        if major != "2":
            return bad(id_, "tpm_old", N_("The TPM is not version 2.0."))
        try:
            rows = crypttab_options(probe.read(CRYPTTAB))
        except ProbeError as e:
            if e.kind == "missing":
                return bad(
                    id_,
                    "no_crypttab",
                    N_("There is no encrypted disk configured to unlock with the TPM."),
                )
            raise
        if any(o.startswith("tpm2-device=") for opts in rows for o in opts):
            return ok(id_, "tpm_bound", N_("The disk is unlocked with the TPM 2.0."))
        return bad(
            id_, "tpm_unused", N_("A TPM 2.0 is present but the disk is not unlocked with it.")
        )
    except ProbeError as e:
        return cannot(id_, e)


def check_secure_boot(probe: Probe, policy: Policy) -> Result:
    id_ = "secure_boot"
    try:
        try:
            data = probe.read_bytes(SECURE_BOOT_VAR, 64)
        except ProbeError as e:
            if e.kind != "missing":
                raise
            if probe.exists(EFI):
                return unknown(id_, "no_variable", N_("The firmware does not report Secure Boot."))
            return bad(
                id_,
                "legacy_boot",
                N_("The computer did not start with UEFI, so Secure Boot is off."),
            )
        if len(data) != 5:  # 4 bytes of attributes and 1 of value
            return unknown(
                id_, "bad_variable", N_("The Secure Boot variable has an unexpected size.")
            )
        value = data[4]
        if value == 1:
            return ok(id_, "on", N_("Secure Boot is on."))
        if value == 0:
            return bad(id_, "off", N_("Secure Boot is off."))
        return unknown(id_, "bad_variable", N_("The Secure Boot variable has an unexpected value."))
    except ProbeError as e:
        return cannot(id_, e)


LOCKDOWN_MODE = re.compile(r"^(?:\w+ )*\[(none|integrity|confidentiality)\](?: \w+)*$")


def check_kernel_lockdown(probe: Probe, policy: Policy) -> Result:
    id_ = "kernel_lockdown"
    try:
        text = probe.read(LOCKDOWN, 256).strip()
    except ProbeError as e:
        return cannot(id_, e)
    m = LOCKDOWN_MODE.match(text) if text.count("[") == 1 else None
    if not m:
        return unknown(id_, "bad_data", N_("The kernel lockdown file has an unexpected form."))
    if m.group(1) == "none":
        return bad(id_, "none", N_("The kernel is not in lockdown mode."))
    return ok(id_, "locked", N_("The kernel is in lockdown mode."))


HISTORY_DATE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})\|")
DAY = 86400.0


def newest_package_change(probe: Probe) -> tuple[float | None, bool]:
    """The newest time of a package change, and whether a date in the future was seen.

    The sources: the last lines of the zypp history and the modification time of the rpm
    database. A time more than a day ahead of the clock is a wrong clock or a forged date:
    it is not used."""
    now = probe.now()
    times: list[float] = []
    future = False
    try:
        for line in probe.tail(ZYPP_HISTORY).split("\n")[-2000:]:
            m = HISTORY_DATE.match(line)
            if not m:
                continue
            try:
                when = dt.datetime(*(int(g) for g in m.groups()), tzinfo=dt.UTC).timestamp()
            except (ValueError, OverflowError):
                continue
            times.append(when)
    except ProbeError:
        pass
    for path in RPM_DBS:
        try:
            times.append(probe.mtime(path))
        except ProbeError:
            continue
    usable = [t for t in times if t <= now + DAY]
    future = len(usable) != len(times)
    return (max(usable) if usable else None), future


def check_update_age(probe: Probe, policy: Policy) -> Result:
    id_ = "update_age"
    newest, future = newest_package_change(probe)
    if newest is None:
        if future:
            return unknown(
                id_,
                "future",
                N_("The dates of the last update are in the future; the clock may be wrong."),
            )
        return unknown(id_, "no_source", N_("The date of the last update cannot be found."))
    age = max(0, int((probe.now() - newest) // DAY))
    if age > policy.max_update_age_days:
        return bad(
            id_,
            "old",
            N_("The last update was {days} days ago; the limit is {limit} days."),
            days=min(age, 99999),
            limit=policy.max_update_age_days,
        )
    return ok(
        id_,
        "recent",
        N_("The last update was {days} days ago; the limit is {limit} days."),
        days=age,
        limit=policy.max_update_age_days,
    )


GVARIANT_UINT = re.compile(r"^(?:uint32 )?([0-9]{1,9})$")
GVARIANT_BOOL = re.compile(r"^(true|false)$")


def gsetting(probe: Probe, schema: str, key: str) -> str:
    return probe.run(("gsettings", "get", schema, key)).strip()


def check_screen_lock(probe: Probe, policy: Policy) -> Result:
    id_ = "screen_lock"
    try:
        enabled = GVARIANT_BOOL.match(gsetting(probe, *GSETTINGS_KEYS[0]))
        lock_delay = GVARIANT_UINT.match(gsetting(probe, *GSETTINGS_KEYS[1]))
        idle = GVARIANT_UINT.match(gsetting(probe, *GSETTINGS_KEYS[2]))
    except ProbeError as e:
        return cannot(id_, e)
    if not (enabled and lock_delay and idle):
        return unknown(id_, "bad_data", N_("The screen lock settings have an unexpected form."))
    if enabled.group(1) != "true":
        return bad(id_, "lock_off", N_("The screen is not locked when it goes idle."))
    seconds_idle = int(idle.group(1))
    if seconds_idle == 0:
        return bad(id_, "never_idle", N_("The screen never goes idle, so it never locks."))
    minutes = -(-(seconds_idle + int(lock_delay.group(1))) // 60)
    if minutes > policy.max_lock_minutes:
        return bad(
            id_,
            "too_late",
            N_("The screen locks after {minutes} minutes; the limit is {limit}."),
            minutes=minutes,
            limit=policy.max_lock_minutes,
        )
    return ok(
        id_,
        "locks",
        N_("The screen locks after {minutes} minutes; the limit is {limit}."),
        minutes=minutes,
        limit=policy.max_lock_minutes,
    )


def ini_values(text: str) -> list[tuple[str, str, str]]:
    """(section, key, value) of an INI-like file, keys in lower case; no interpolation."""
    section, rows = "", []
    for raw in lines_of(text):
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
        elif "=" in line:
            key, _, value = line.partition("=")
            rows.append((section, key.strip().lower(), value.strip().lower()))
    return rows


def check_autologin(probe: Probe, policy: Policy) -> Result:
    id_ = "autologin"
    seen = False
    try:
        for path in GDM_CONFIGS:
            try:
                rows = ini_values(probe.read(path))
            except ProbeError as e:
                if e.kind == "missing":
                    continue
                raise
            seen = True
            for section, key, value in rows:
                if (
                    section == "daemon"
                    and key in ("automaticloginenable", "timedloginenable")
                    and value in ("true", "1", "yes")
                ):
                    return bad(
                        id_,
                        "autologin_on",
                        N_("A user is logged in automatically, without a password."),
                    )
    except ProbeError as e:
        return cannot(id_, e)
    if seen:
        return ok(id_, "off", N_("Nobody is logged in automatically."))
    return ok(id_, "default_off", N_("Nobody is logged in automatically (the setting is not set)."))


def check_firewall(probe: Probe, policy: Policy) -> Result:
    id_ = "firewall"
    try:
        try:
            running = bool(probe.read(FIREWALLD_CGROUP, 4096).strip())
        except ProbeError as e:
            if e.kind != "missing":
                raise
            running = False
            if not probe.exists(SYSTEM_SLICE):
                return unknown(id_, "no_cgroup", N_("The list of running services cannot be read."))
        if not running:
            if any(probe.exists(u) for u in FIREWALLD_UNITS):
                return bad(id_, "stopped", N_("The firewall is installed but not running."))
            return bad(id_, "absent", N_("No firewall service was found."))
        try:
            for _section, key, value in ini_values(probe.read(FIREWALLD_CONF)):
                if key == "defaultzone" and value == "trusted":
                    return bad(
                        id_,
                        "trusted_zone",
                        N_("The firewall runs but its default zone trusts every connection."),
                    )
        except ProbeError as e:
            if e.kind != "missing":
                raise
        return ok(id_, "running", N_("The firewall is running."))
    except ProbeError as e:
        return cannot(id_, e)


def check_selinux(probe: Probe, policy: Policy) -> Result:
    id_ = "selinux"
    try:
        try:
            value = probe.read(SELINUX_ENFORCE, 16).strip()
        except ProbeError as e:
            if e.kind != "missing":
                raise
            lsm = probe.read(LSM_LIST, 1024).strip().split(",")
            if "selinux" in lsm:
                return unknown(
                    id_, "no_enforce", N_("SELinux is loaded but its mode cannot be read.")
                )
            return bad(id_, "disabled", N_("SELinux is not enabled."))
    except ProbeError as e:
        return cannot(id_, e)
    if value == "1":
        return ok(id_, "enforcing", N_("SELinux is enforcing."))
    if value == "0":
        return bad(id_, "permissive", N_("SELinux is permissive: it logs but does not block."))
    return unknown(id_, "bad_data", N_("The SELinux mode has an unexpected form."))


def check_snapshots(probe: Probe, policy: Policy) -> Result:
    id_ = "snapshots"
    try:
        mount = root_mount(probe)
        if mount.fstype == "btrfs" and SNAPSHOT_ROOT.search(mount.root):
            return ok(
                id_,
                "booted_snapshot",
                N_("The system runs from a snapshot, so snapshots are taken."),
            )
        try:
            configs = [
                n
                for n in probe.listdir(SNAPPER_CONFIGS)
                if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", n)
            ]
        except ProbeError as e:
            if e.kind != "missing":
                raise
            configs = []
        if configs:
            return ok(id_, "snapper", N_("Snapshots are set up with snapper."))
        if mount.fstype != "btrfs":
            return bad(
                id_, "no_btrfs", N_("The root file system cannot take snapshots (it is not btrfs).")
            )
        return bad(id_, "none", N_("No automatic snapshots are set up."))
    except ProbeError as e:
        return cannot(id_, e)


def split_nmcli(line: str) -> str | None:
    """The type of a terse nmcli line NAME:TYPE (a colon inside a name is written \\:)."""
    if ":" not in line:
        return None
    return line.rsplit(":", 1)[1].strip()


def check_vpn_profile(probe: Probe, policy: Policy) -> Result:
    id_ = "vpn_profile"
    try:
        out = probe.run(NMCLI)
        count = 0
        for line in lines_of(out, 5000):
            if not line.strip():
                continue
            if split_nmcli(line) in ("vpn", "wireguard"):
                count += 1
    except ProbeError as e:
        return cannot(id_, e)
    if count:
        return ok(id_, "present", N_("{n} VPN profiles are set up."), n=count)
    return bad(id_, "none", N_("No VPN profile is set up."))


def check_empty_passwords(probe: Probe, policy: Policy) -> Result:
    id_ = "empty_passwords"
    try:
        empty = 0
        for line in lines_of(probe.read(ACCOUNTS)):
            fields = line.split(":")
            if len(fields) >= 2 and fields[0] and not line.startswith("#") and fields[1] == "":
                empty += 1
        if empty:
            return bad(id_, "empty", N_("{n} accounts have an empty password."), n=empty)
        try:
            for line in lines_of(probe.read(SHADOW)):
                fields = line.split(":")
                if len(fields) >= 2 and fields[0] and not line.startswith("#") and fields[1] == "":
                    empty += 1
        except ProbeError as e:
            if e.kind in ("denied", "missing"):
                return unknown(
                    id_,
                    "shadow_denied",
                    N_("Needs administrator rights; the account list shows no empty password."),
                )
            raise
        if empty:
            return bad(id_, "empty", N_("{n} accounts have an empty password."), n=empty)
        return ok(id_, "none_empty", N_("No account has an empty password."))
    except ProbeError as e:
        return cannot(id_, e)


def sshd_ports(probe: Probe) -> tuple[set[int], bool]:
    """Ports named by Port lines of sshd_config (and the files it includes from the folder).

    Returns the ports (22 always) and whether a file was unreadable."""
    ports, unreadable = {22}, False
    paths = [SSHD_CONFIG]
    try:
        paths += [
            f"{SSHD_CONFIG_D}/{n}" for n in probe.listdir(SSHD_CONFIG_D) if n.endswith(".conf")
        ][:64]
    except ProbeError as e:
        unreadable = e.kind not in ("missing",)
    for path in paths:
        try:
            text = probe.read(path)
        except ProbeError as e:
            unreadable = unreadable or e.kind not in ("missing",)
            continue
        for raw in lines_of(text, 5000):
            words = raw.split("#", 1)[0].split()
            if not words:
                continue
            if words[0].lower() == "match":
                break
            if (
                words[0].lower() == "port"
                and len(words) == 2
                and words[1].isascii()
                and words[1].isdigit()
            ):
                port = int(words[1])
                if 0 < port < 65536 and len(ports) < 64:
                    ports.add(port)
    return ports, unreadable


def parse_address(hex_addr: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address of a /proc/net/tcp column: each 32-bit word is written in host order."""
    if not re.fullmatch(r"(?:[0-9A-Fa-f]{8}|[0-9A-Fa-f]{32})", hex_addr):
        return None
    words = [bytes.fromhex(hex_addr[i : i + 8])[::-1] for i in range(0, len(hex_addr), 8)]
    raw = b"".join(words)
    return ipaddress.IPv4Address(raw) if len(raw) == 4 else ipaddress.IPv6Address(raw)


def is_local(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Loopback, also written as an IPv4-mapped IPv6 address."""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return addr.is_loopback


@dataclass
class Listeners:
    exposed: set[int] = field(default_factory=set)  # TCP ports that listen on a network address
    local: int = 0
    bad_rows: int = 0


def listeners(probe: Probe) -> Listeners:
    """The listening TCP sockets of /proc/net/tcp and tcp6. Rows that do not parse are
    counted, not guessed."""
    out = Listeners()
    for path in TCP_TABLES:
        try:
            text = probe.read(path, 4 * MAX_FILE)
        except ProbeError as e:
            if e.kind == "missing" and path.endswith("tcp6"):
                continue  # a kernel without IPv6
            raise
        rows = lines_of(text)
        for number, row in enumerate(rows):
            if number == 0 or not row.strip():
                continue  # the header
            fields = row.split()
            if len(fields) < 4:
                out.bad_rows += 1
                continue
            if fields[3] != "0A":  # only LISTEN
                continue
            host, sep, port_hex = fields[1].rpartition(":")
            addr = parse_address(host) if sep else None
            if addr is None or not re.fullmatch(r"[0-9A-Fa-f]{4}", port_hex):
                out.bad_rows += 1
                continue
            port = int(port_hex, 16)
            if is_local(addr):
                out.local += 1
            else:
                out.exposed.add(port)
    return out


def check_ssh_exposure(probe: Probe, policy: Policy) -> Result:
    id_ = "ssh_exposure"
    try:
        found = listeners(probe)
        ports, unreadable = sshd_ports(probe)
    except ProbeError as e:
        return cannot(id_, e)
    hit = tuple(sorted(found.exposed & ports))
    if hit:
        return Result(
            id_, FAIL, "listening", N_("SSH listens on a network address."), {}, hit[:MAX_PORTS]
        )
    if found.bad_rows:
        return unknown(
            id_, "bad_rows", N_("{n} rows of the socket table could not be read."), n=found.bad_rows
        )
    if unreadable:
        return unknown(
            id_,
            "config_unreadable",
            N_("The SSH settings cannot be read, so its ports are not all known."),
        )
    return ok(id_, "not_listening", N_("SSH does not listen on a network address."))


def check_open_ports(probe: Probe, policy: Policy) -> Result:
    id_ = "open_ports"
    try:
        found = listeners(probe)
    except ProbeError as e:
        return cannot(id_, e)
    if found.exposed:
        ports = tuple(sorted(found.exposed))
        return Result(
            id_,
            FAIL,
            "open",
            N_("{n} TCP ports listen on a network address."),
            {"n": len(ports)},
            ports[:MAX_PORTS],
        )
    if found.bad_rows:
        return unknown(
            id_, "bad_rows", N_("{n} rows of the socket table could not be read."), n=found.bad_rows
        )
    return ok(id_, "none_open", N_("No TCP port listens on a network address."))


CHECKS: tuple[tuple[str, Callable[[Probe, Policy], Result]], ...] = (
    ("disk_encryption", check_disk_encryption),
    ("tpm_unlock", check_tpm_unlock),
    ("secure_boot", check_secure_boot),
    ("kernel_lockdown", check_kernel_lockdown),
    ("update_age", check_update_age),
    ("screen_lock", check_screen_lock),
    ("autologin", check_autologin),
    ("firewall", check_firewall),
    ("selinux", check_selinux),
    ("snapshots", check_snapshots),
    ("vpn_profile", check_vpn_profile),
    ("empty_passwords", check_empty_passwords),
    ("ssh_exposure", check_ssh_exposure),
    ("open_ports", check_open_ports),
)
CHECK_IDS = tuple(i for i, _ in CHECKS)


def run_check(
    probe: Probe, policy: Policy, id_: str, func: Callable[[Probe, Policy], Result]
) -> Result:
    """One check; an exception is "unknown" and its text is dropped."""
    try:
        result = func(probe, policy)
    except ProbeError as e:
        return cannot(id_, e)
    except Exception:  # noqa: BLE001 - a check must never take the report down
        return unknown(id_, "crashed", N_("The check stopped on data it did not expect."))
    if result.id != id_:
        return unknown(id_, "crashed", N_("The check stopped on data it did not expect."))
    return result


# --- the report -----------------------------------------------------------------------


def machine_id(probe: Probe, salt: str) -> str | None:
    """HMAC-SHA256(salt, "vilna-compliance:" + machine id), first 32 hex digits, or None."""
    try:
        raw = probe.read(MACHINE_ID, 128).strip().lower()
    except Exception:  # noqa: BLE001 - the id is optional; whatever went wrong, it is null
        return None
    if not re.fullmatch(r"[0-9a-f]{32}", raw):
        return None
    mac = hmac.new(salt.encode("utf-8"), b"vilna-compliance:" + raw.encode("ascii"), hashlib.sha256)
    return mac.hexdigest()[:32]


OS_FIELD = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


def os_info(probe: Probe) -> dict[str, str | None]:
    """ID and VERSION_ID of os-release when they are plain words; nothing else is kept."""
    out: dict[str, str | None] = {"id": None, "version": None}
    try:
        text = probe.read(OS_RELEASE, 64 * 1024)
        lines = lines_of(text, 2000)
    except Exception:  # noqa: BLE001 - optional information
        return out
    for line in lines:
        key, _, value = line.partition("=")
        value = value.strip().strip('"')
        if key == "ID" and OS_FIELD.match(value):
            out["id"] = value
        elif key == "VERSION_ID" and OS_FIELD.match(value):
            out["version"] = value
    return out


@dataclass
class Report:
    machine_id: str | None
    collected_on: str
    os: dict[str, str | None]
    policy: Policy
    results: list[Result]

    def counts(self) -> dict[str, int]:
        return {s: sum(1 for r in self.results if r.status == s) for s in STATUSES}

    @property
    def exit_code(self) -> int:
        counts = self.counts()
        return 1 if counts[FAIL] else 3 if counts[UNKNOWN] else 0

    def to_dict(self) -> dict[str, object]:
        counts = self.counts()
        return {
            "schema": SCHEMA,
            "tool": "vilna-compliance",
            "machine_id": self.machine_id,
            "collected_on": self.collected_on,
            "os": self.os,
            "policy": {
                "max_update_age_days": self.policy.max_update_age_days,
                "max_lock_minutes": self.policy.max_lock_minutes,
            },
            "summary": {**counts, "compliant": counts[PASS] == len(self.results) > 0},
            "checks": [
                {
                    "id": r.id,
                    "status": r.status,
                    "code": r.code,
                    "reason": r.text(),
                    **({"ports": list(r.ports)} if r.ports else {}),
                }
                for r in self.results
            ],
        }


def collect(
    probe: Probe,
    policy: Policy | None = None,
    salt: str = PUBLIC_SALT,
    only: Sequence[str] | None = None,
) -> Report:
    policy = policy or Policy()
    wanted = set(only) if only is not None else set(CHECK_IDS)
    results = [run_check(probe, policy, i, f) for i, f in CHECKS if i in wanted]
    try:
        day = dt.datetime.fromtimestamp(probe.now(), dt.UTC).date().isoformat()
    except (OverflowError, OSError, ValueError, TypeError):
        day = "1970-01-01"
    return Report(machine_id(probe, salt), day, os_info(probe), policy, results)


def render_json(report: Report) -> str:
    return json.dumps(report.to_dict(), indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def render_text(report: Report, translate: Callable[[str], str] = ENGLISH) -> str:
    words = {
        PASS: translate(N_("PASS")),
        FAIL: translate(N_("FAIL")),
        UNKNOWN: translate(N_("UNKNOWN")),
    }
    counts = report.counts()
    lines = [
        clean(translate(N_("Compliance report"))) + f" ({report.collected_on})",
        "",
    ]
    lines += [f"{clean(words[r.status])}  {r.id}: {r.text(translate)}" for r in report.results]
    summary = translate(N_("{passed} passed, {failed} failed, {unknown} unknown"))
    try:
        lines += [
            "",
            clean(
                summary.format(passed=counts[PASS], failed=counts[FAIL], unknown=counts[UNKNOWN])
            ),
        ]
    except (KeyError, IndexError, ValueError):
        lines += ["", f"{counts[PASS]} passed, {counts[FAIL]} failed, {counts[UNKNOWN]} unknown"]
    return "\n".join(lines) + "\n"


# --- command line ---------------------------------------------------------------------


def read_salt(args: argparse.Namespace) -> str:
    salt = args.salt
    if args.salt_file:
        try:
            with open(args.salt_file, "rb") as f:
                salt = f.read(SALT_MAX + 1).decode("utf-8").strip()
        except (OSError, UnicodeDecodeError):
            raise ValueError("the salt file cannot be read") from None
    elif salt is None:
        salt = os.environ.get("VILNA_COMPLIANCE_SALT")
    if salt is None:
        return PUBLIC_SALT
    if not (SALT_MIN <= len(salt) <= SALT_MAX) or not salt.isprintable() or not salt.isascii():
        raise ValueError(f"the salt must be {SALT_MIN}-{SALT_MAX} printable ASCII characters")
    return salt


def write_output(path: str, text: str) -> None:
    """A new or ordinary file, mode 0600; a link is not followed."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not an ordinary file")
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="vilna_compliance.py",
        description="Local compliance report of this workstation. Sends nothing.",
    )
    p.add_argument("--format", choices=("json", "text"), default="json")
    p.add_argument("--lang", help="language of --format text (one of the 15 of ADR 0009)")
    p.add_argument("--localedir", help="folder with <lang>/LC_MESSAGES/vilna-compliance.mo")
    p.add_argument("--root", default="/", help="read this folder as the computer (a mounted image)")
    p.add_argument("--max-update-age-days", type=int, default=DEFAULT_UPDATE_DAYS)
    p.add_argument("--max-lock-minutes", type=int, default=DEFAULT_LOCK_MINUTES)
    p.add_argument("--salt", help="salt of machine_id (visible in ps: prefer --salt-file)")
    p.add_argument("--salt-file")
    p.add_argument("--only", help="comma-separated check ids")
    p.add_argument("--list", action="store_true", help="print the check ids and stop")
    p.add_argument("-o", "--output", help="write the report here instead of stdout")
    net = p.add_mutually_exclusive_group()
    net.add_argument("--no-network", action="store_true", help="the default and the only mode")
    net.add_argument("--network", action="store_true", help="refused: this tool sends nothing")
    return p


def main(argv: Sequence[str] | None = None, probe: Probe | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    if args.network:
        print(
            "error: this tool never uses the network; there is no --network mode", file=sys.stderr
        )
        return 2
    if args.list:
        print("\n".join(CHECK_IDS))
        return 0
    only = None
    if args.only is not None:
        only = [i.strip() for i in args.only.split(",") if i.strip()]
        unknown_ids = [i for i in only if i not in CHECK_IDS]
        if unknown_ids or not only:
            print("error: unknown check id; see --list", file=sys.stderr)
            return 2
    if not (1 <= args.max_update_age_days <= 3650) or not (1 <= args.max_lock_minutes <= 1440):
        print(
            "error: --max-update-age-days is 1-3650 and --max-lock-minutes is 1-1440",
            file=sys.stderr,
        )
        return 2
    if args.lang is not None and args.lang not in LANGUAGES:
        print("error: --lang is not one of the supported languages", file=sys.stderr)
        return 2
    try:
        salt = read_salt(args)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if probe is None:
        if not os.path.isdir(args.root):
            print("error: --root is not a folder", file=sys.stderr)
            return 2
        probe = SystemProbe(args.root)
    report = collect(probe, Policy(args.max_update_age_days, args.max_lock_minutes), salt, only)
    if args.format == "json":
        text = render_json(report)
    else:
        text = render_text(report, Translator(args.lang, args.localedir))
    if args.output:
        try:
            write_output(args.output, text)
        except OSError:
            print("error: the output file cannot be written", file=sys.stderr)
            return 2
    else:
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if reconfigure:  # a translated text must not fail in a terminal that is not UTF-8
            reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.write(text)
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
