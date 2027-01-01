# SPDX-License-Identifier: GPL-3.0-or-later
"""The classic wizard without GTK: its steps, its texts and how it fills the plan.

image/docs/installer.md, section 1.7: «Without the assistant» opens the same
steps as an ordinary step-by-step wizard with the same plan. It needs no
model: the person chooses everything with ordinary controls, and the wizard
writes it with the setters of the plan's own module
(``vilna_mcp_installer.plan``), which check every value as they do for
Gloxi. The validator of that module decides at the end, the same as after
the conversation; the Sandro screen (R4) comes next.

The wizard is the only way to make a manual layout: its partition editor
(``editor_*`` here, ``wizard_window.PartitionEditor`` on the screen) writes
``disk.partitions``, which Gloxi cannot set.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vilna_mcp_installer import machine as machines
from vilna_mcp_installer import plan as plans

from vilna_installer import conversation as conv
from vilna_installer import layout, start

GiB = plans.GiB
MiB = plans.MiB
EFI_SIZE = 512 * MiB

# Steps of the wizard, in order: the parts of the plan, then the summary.
STEPS = (
    "languages",
    "network",
    "disk",
    "encryption",
    "user",
    "time",
    "privacy",
    "vpn",
    "summary",
)

# Texts (msgids of locale/*.po). A new one needs every translation
# (ADR 0009); the tests fail without them.
SUMMARY = "Summary"
STEP_OF = "Step {number} of {count}: {title}"
BACK = "Back"
NEXT = "Next"
LANGUAGES_LEAD = "Which languages do you write in? The first one chosen is the main language."
MAIN_LANGUAGE = "Main language"
KEYBOARDS = "Keyboard layouts"
ANOTHER_KEYBOARD = "Another keyboard layout"
NONE = "None"
NETWORK_LEAD = "A network is not needed: everything for installing is already on the USB stick."
WIFI_NETWORKS = "Wi-Fi networks"
SCAN_AGAIN = "Look for networks again"
NO_WIFI = "No Wi-Fi networks found."
CONNECTED = "Connected"
SECURED = "Password-protected"
DISK_LEAD = "Choose the disk for Vilna and what to do with it."
DISKS = "Disks"
# The disks are read once; a disk plugged in later needs this (issue #508).
SCAN_DISKS = "Look for disks again"
DISKS_FOUND = "Disks found: {count}"
NO_DISKS = "No disks found."
WHAT_TO_DO = "What to do with the disk"
ERASE_AND_INSTALL = "Erase the whole disk and install Vilna"
MANUAL_HINT = "Choose the partitions yourself in the partition editor"
EMPTY_DISK = "Empty"
FREE = "{size} free"
# A file system straight on the disk: there is nowhere to add a partition.
NO_TABLE = "This disk holds data without a partition table, so no partition can be added here."
NO_TABLE_ERASE = "To use it, go back and choose to erase the whole disk."
WILL_ERASE = "Everything on this disk will be erased: {what}."
OPEN_EDITOR = "Open the partition editor"
EDITOR_TITLE = "Partition editor"
EDITOR_LEAD = (
    "Choose what each partition is for. Partitions you do not use stay as they are. "
    "New partitions go into the largest free space."
)
EXISTING = "Partitions on the disk"
NEW_PARTITIONS = "New partitions"
ADD_PARTITION = "Add a partition"
REMOVE = "Remove"
SUGGEST = "Suggest a layout"
USE = "Use"
FORMAT = "Format (erase)"
SIZE_GIB = "Size, GiB"
UNIT_TIB = "{n} TiB"
UNIT_GIB = "{n} GiB"
UNIT_MIB = "{n} MiB"
# The layout names xkb gives in English; the languages' own keyboards are
# named in the person's language («Ukrainian, English (US)» was English on
# a Ukrainian screen, VM test Build15.30). Any other layout keeps xkb's name.
LAYOUT_NAMES = (
    "Ukrainian", "English (US)", "Spanish", "Polish", "German", "French",
    "Italian", "Romanian", "Czech", "Lithuanian", "Portuguese",
)  # fmt: skip
# What the screen reader says for a new partition's use, size and «Remove» (several look alike).
NEW_PARTITION = "New partition {n}"
NOT_USED = "Not used, keep"
USE_EFI = "EFI system partition"
USE_SYSTEM = "System"
USE_HOME = "Home folders"
USE_SWAP = "Swap"
PARTITIONS_CHOSEN = "Partitions chosen: {count}"
ENCRYPTION_LEAD = "Encryption keeps your files safe if the computer or the disk is lost or stolen."
TPM_HINT = (
    "The disk opens by itself on this computer; a recovery key opens it if something "
    "changes. Recommended."
)
NO_TPM = "This computer has no TPM 2.0 chip, so this way is not available."
PASSPHRASE_HINT = "You type the passphrase every time the computer starts."
PASSWORD_TITLE = "Password"
PIN_HINT = (
    "Like the first way, plus a PIN of 6 to 20 digits at every start: a stolen computer "
    "does not even reach the login screen."
)
NONE_HINT = "Anyone who has the disk can read your files."
# The wizard shows the key on the Sandro screen, after the last step, not next.
KEY_NEXT = "Before the installation starts, the Sandro screen shows the recovery key; keep it safe."
FULL_NAME = "Your name"
USERNAME = "Login name"
HOSTNAME = "Computer name"
TIME_ZONE = "Time zone"
REGION = "Date and number formats"
PRIVACY_LEAD = (
    "Gloxi works right on this computer, and what you tell it stays here. A cloud model is "
    "off now; you can choose it after the first login, and then the privacy gateway hides "
    "names and numbers before anything leaves the computer."
)
DISK_CHANGES = "What happens to the disk"
STILL_TO_DO = "Still to do"
READY = "The plan is ready. The next screen, from Sandro, shows exactly what will change."
NEEDED_TEXT = "Fill in this step."
WORTH_KNOWING = "Worth knowing"
BITLOCKER_KEY = (
    "Windows on this disk uses BitLocker. After Vilna is installed, Windows may ask for its "
    "recovery key (48 digits) once. Save the key before going on: it is in your Microsoft "
    "account or on the printout you made."
)
CHANGE_ERASE = "{name} ({size}{what}) will be erased"
CHANGE_KEEP = "{name} ({size}{what}) stays as it is"
CHANGE_USE = "{name} ({size}) is used as {use}, its files stay"
CHANGE_CREATE = "A new partition of {size} is created{use}"
CHANGE_MANUAL = "Partitions are chosen in the partition editor"
NAME_NEEDED = "Type your name."
BAD_FULL_NAME = "Write your name without «,» and «:», for example «Olena Shevchenko»."
BAD_USERNAME = (
    "A login name starts with a Latin letter and has only small Latin letters, digits, «-» and «_»."
)
TAKEN_USERNAME = "The system already uses this login name; choose another."
BAD_HOSTNAME = "A computer name has only small Latin letters, digits and «-»."
CHOOSE_DISK = "Choose a disk."
CHOOSE = "Choose one of the options."
WIFI_NOT_CONNECTED = "Connect to the Wi-Fi network first, or choose another way."
# The VPN step (ADR 0027 section 2): DNS is encrypted already, so the step
# offers more protection and never promises anonymity. Only the classic
# wizard has it; after the conversation Gloxi asks on the first start. In all
# main languages, like the crash reports question.
VPN_TITLE = "VPN"
VPN_LEAD = (
    "Your connection is already protected: Vilna encrypts DNS, so the network you are on "
    "does not see which sites you look up."
)
VPN_QUESTION = "Do you want even more protection with a VPN?"
VPN_EXPLAIN = (
    "A VPN hides your traffic from the network you are on (a cafe, a hotel) and your "
    "address from websites. The VPN provider sees where you go, so we only suggest proven "
    "ones."
)
VPN_PROTON = "Sign in to Proton VPN"
VPN_PROTON_HINT = "After the first login Gloxi opens the Proton VPN app, and you sign in there."
VPN_SIGNUP = "Create a free Proton account"
VPN_SIGNUP_HINT = (
    "5 countries, 1 device at a time. After the first login Gloxi opens Proton's sign-up "
    "page, then the app."
)
VPN_MULLVAD = "I have a Mullvad account number or code"
VPN_MULLVAD_HINT = (
    "For the most anonymity: no email, only an account number. After the first login Gloxi "
    "opens the Mullvad app."
)
VPN_SKIP = "Skip"
VPN_SKIP_HINT = "You can turn on a VPN later: ask Gloxi, or type /vpn in its window."
VPN_NOT_SEEN = (
    "You sign in only in the provider's own app: Vilna and Gloxi never see your password, "
    "account number or code."
)
VPN_NEEDED = "Choose an answer about the VPN."
VPN_ANSWERS = {
    "proton": (VPN_PROTON, VPN_PROTON_HINT),
    "proton_signup": (VPN_SIGNUP, VPN_SIGNUP_HINT),
    "mullvad": (VPN_MULLVAD, VPN_MULLVAD_HINT),
    "skip": (VPN_SKIP, VPN_SKIP_HINT),
}
VPN_TEXTS = (
    VPN_TITLE,
    VPN_LEAD,
    VPN_QUESTION,
    VPN_EXPLAIN,
    *(t for pair in VPN_ANSWERS.values() for t in pair),
    VPN_NOT_SEEN,
    VPN_NEEDED,
)

USE_TEXT = {
    None: NOT_USED,
    "efi": USE_EFI,
    "system": USE_SYSTEM,
    "home": USE_HOME,
    "swap": USE_SWAP,
}

# What this version's engine cannot write yet (``layout.problems``).
NEW_EFI_BESIDE_EFI = (
    "The disk has an EFI system partition already. Choose it (formatted or not) instead "
    "of a new one."
)

HOME_NOT_ENCRYPTED = (
    "The home partition keeps its files and stays unencrypted: anyone who takes the disk out "
    "can read them. Format it to encrypt it."
)

# The validator's codes (vilna_mcp_installer.plan) in words for the person.
PROBLEM_TEXT = {
    "wifi_password": "Type the Wi-Fi password and connect.",
    "user_password": "Type the password for the account.",
    "passphrase": "Type the passphrase for the disk.",
    "pin": "Type the start PIN for the disk.",
    "disks_changed": "The disks changed (a disk added or removed?). Choose the disk again.",
    "no_target": "The chosen disk is not in the computer now. Choose the disk again.",
    "ambiguous_target": "Two disks have the same id. Unplug the one that is not meant for Vilna.",
    "ambiguous_partition": (
        "Two partitions have the same id, so they cannot be told apart. Choose another disk."
    ),
    "boot_medium": "This is the USB stick Vilna is running from. Choose another disk.",
    "read_only": "This disk is read-only. Choose another disk.",
    "too_small": "There is not enough room: Vilna needs at least 40 GiB.",
    "not_enough_space": "There is not enough free space for these partitions.",
    "efi_too_small": "The EFI system partition needs at least 256 MiB.",
    "needs_manual": (
        "This disk has RAID, LVM or a filesystem Vilna does not know: only the partition "
        "editor can use it."
    ),
    "manual_needs_editor": "Choose the partitions in the partition editor.",
    "needs_one_efi": "Choose exactly one EFI system partition.",
    "needs_one_system": "Choose exactly one partition for the system.",
    "must_format": "The system and swap partitions are always formatted.",
    "not_efi": "This partition is not an EFI system partition; format it or choose another.",
    "home_unreadable": (
        "This partition cannot be kept for home folders; format it or choose another."
    ),
    "home_not_linux": "Only a Linux partition can be kept for home folders; format it.",
    "partition_twice": "A partition is chosen twice.",
    "one_home": "Choose at most one partition for home folders.",
    "one_swap": "Choose at most one swap partition.",
    "home_not_encrypted": HOME_NOT_ENCRYPTED,
    layout.NEW_EFI_BESIDE_EFI: NEW_EFI_BESIDE_EFI,
    "later_stage": "This comes in a later version of Vilna.",
    "bitlocker_recovery_key": BITLOCKER_KEY,
    "reserved_username": TAKEN_USERNAME,
    "bad_full_name": BAD_FULL_NAME,
    "bad_username": BAD_USERNAME,
    "bad_hostname": BAD_HOSTNAME,
    "bad_crash_reports": conv.CRASH_NEEDED,
    "bad_vpn": VPN_NEEDED,
}
# Settled on the Sandro screen that follows (alpha item 17), not in the wizard.
LATER_SCREEN = frozenset({"recovery_key", "confirmed_invalid"})

TEXTS = (
    UNIT_TIB,
    UNIT_GIB,
    UNIT_MIB,
    *LAYOUT_NAMES,
    SUMMARY,
    STEP_OF,
    BACK,
    NEXT,
    LANGUAGES_LEAD,
    MAIN_LANGUAGE,
    KEYBOARDS,
    ANOTHER_KEYBOARD,
    NONE,
    NETWORK_LEAD,
    WIFI_NETWORKS,
    SCAN_AGAIN,
    NO_WIFI,
    CONNECTED,
    SECURED,
    DISK_LEAD,
    DISKS,
    SCAN_DISKS,
    DISKS_FOUND,
    NO_DISKS,
    WHAT_TO_DO,
    ERASE_AND_INSTALL,
    MANUAL_HINT,
    EMPTY_DISK,
    FREE,
    NO_TABLE,
    NO_TABLE_ERASE,
    WILL_ERASE,
    OPEN_EDITOR,
    EDITOR_TITLE,
    EDITOR_LEAD,
    EXISTING,
    NEW_PARTITIONS,
    ADD_PARTITION,
    REMOVE,
    SUGGEST,
    USE,
    FORMAT,
    SIZE_GIB,
    NEW_PARTITION,
    PASSWORD_TITLE,
    NOT_USED,
    USE_EFI,
    USE_SYSTEM,
    USE_HOME,
    USE_SWAP,
    PARTITIONS_CHOSEN,
    ENCRYPTION_LEAD,
    TPM_HINT,
    NO_TPM,
    PASSPHRASE_HINT,
    PIN_HINT,
    NONE_HINT,
    KEY_NEXT,
    FULL_NAME,
    USERNAME,
    HOSTNAME,
    TIME_ZONE,
    REGION,
    PRIVACY_LEAD,
    DISK_CHANGES,
    STILL_TO_DO,
    READY,
    NEEDED_TEXT,
    WORTH_KNOWING,
    CHANGE_ERASE,
    CHANGE_KEEP,
    CHANGE_USE,
    CHANGE_CREATE,
    CHANGE_MANUAL,
    NAME_NEEDED,
    CHOOSE_DISK,
    CHOOSE,
    WIFI_NOT_CONNECTED,
    *VPN_TEXTS,
    *(
        t
        for t in PROBLEM_TEXT.values()
        if t not in (TAKEN_USERNAME, BAD_USERNAME, BAD_HOSTNAME, BITLOCKER_KEY, VPN_NEEDED)
    ),
    BITLOCKER_KEY,
    BAD_USERNAME,
    TAKEN_USERNAME,
    BAD_HOSTNAME,
)

# Layouts that type Latin letters; with none of them the wizard adds «us».
NON_LATIN = frozenset({"ua", "ru", "by", "bg", "mk", "rs", "gr", "il", "ge", "am", "ara", "ir"})

# Ukrainian letters in Latin, the official transliteration (Cabinet of
# Ministers resolution 55 of 2010), for suggesting a login name; other
# letters lose their marks.
UK_LATIN = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "h",
    "ґ": "g",
    "д": "d",
    "е": "e",
    "є": "ie",
    "ж": "zh",
    "з": "z",
    "и": "y",
    "і": "i",
    "ї": "i",
    "й": "i",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ь": "",
    "ю": "iu",
    "я": "ia",
    "'": "",
    "’": "",
    "ʼ": "",
    # Latin letters that do not split into a letter and a mark (NFKD).
    "ł": "l",
    "ø": "o",
    "đ": "d",
    "ß": "ss",
    "æ": "ae",
    "œ": "oe",
    "þ": "th",
}


def latin(text: str) -> str:
    """Small Latin letters and digits of a name: «Олена Ковальчук» → «olena kovalchuk»."""
    out = []
    for ch in text.casefold():
        if ch in UK_LATIN:
            out.append(UK_LATIN[ch])
            continue
        base = unicodedata.normalize("NFKD", ch)
        out.append("".join(c for c in base if c.isascii() and (c.isalnum() or c == " ")))
    return " ".join("".join(out).split())


def suggest_username(full_name: str) -> str:
    """The first word of the name in Latin letters, if it makes a valid login name."""
    words = latin(full_name).split()
    name = words[0][:31] if words else ""
    if not name or not plans.USERNAME_RE.match(name) or name in plans.RESERVED_USERS:
        return ""
    return name


def suggest_hostname(username: str) -> str:
    return f"{username}-vilna" if username else "vilna"


def keyboards_for(locales: list[str], extra: str | None = None) -> list[str]:
    """The keyboard of each language, «us» when none types Latin, and one more if chosen."""
    out: list[str] = []
    for loc in locales:
        code = loc.split("_")[0].split(".")[0]
        kbd = machines.KEYBOARD_OF.get(code)
        if kbd and kbd not in out:
            out.append(kbd)
    if not any(k.split("(")[0] not in NON_LATIN for k in out):
        out.append("us")
    if extra and extra not in out:
        out.append(extra)
    return out


def _same(text: str) -> str:
    return text


def size_text(n: int, _: start.Texts = _same) -> str:
    """«512 GiB»; the unit is translated («ГіБ», «Gio») when ``_`` is given."""
    if n >= 1000 * GiB:
        return _(UNIT_TIB).format(n=f"{n / (1024 * GiB):.1f}")
    if n >= GiB:
        return _(UNIT_GIB).format(n=f"{n / GiB:.0f}")
    return _(UNIT_MIB).format(n=f"{n / MiB:.0f}")


def layout_name(name: str, _: start.Texts = _same) -> str:
    return _(name) if name in LAYOUT_NAMES else name


def disk_title(disk: dict[str, Any], _: start.Texts = _same) -> str:
    """«Demo SSD 512 · 512 GiB»; the model is external text (shown, never markup)."""
    model = disk.get("model") or disk.get("name") or disk.get("id")
    return f"{model} · {size_text(disk.get('size', 0), _)}"


def disk_subtitle(disk: dict[str, Any], _: start.Texts) -> str:
    parts = []
    if disk.get("empty"):
        parts.append(_(EMPTY_DISK))
    parts.extend(disk.get("systems") or [])
    encrypted = sorted({p["encrypted"] for p in disk.get("partitions", []) if p.get("encrypted")})
    parts.extend(e.capitalize() if e != "bitlocker" else "BitLocker" for e in encrypted)
    if not disk.get("empty") and disk.get("largest_free", 0) >= GiB:
        parts.append(_(FREE).format(size=size_text(disk["largest_free"], _)))
    return " · ".join([disk.get("name", ""), *parts])


def has_bitlocker(disk: dict[str, Any] | None) -> bool:
    return any(p.get("encrypted") == "bitlocker" for p in (disk or {}).get("partitions", []))


def erased_by_replace(disk: dict[str, Any]) -> str | None:
    """What «Erase the whole disk» loses, in a few words; None when nothing."""
    what = list(disk.get("systems") or [])
    holds = [p for p in disk.get("partitions", []) if p.get("holds_data")]
    if holds and not what:
        what = [p.get("label") or p.get("name") for p in holds][:3]
    return ", ".join(w for w in what if w) or None


def partition_title(part: dict[str, Any], _: start.Texts = _same) -> str:
    what = [part.get("label"), part.get("system"), part.get("fstype")]
    words = " · ".join(dict.fromkeys(w for w in what if w))
    return f"{part.get('name')} · {size_text(part.get('size', 0), _)}" + (
        f" · {words}" if words else ""
    )


def change_text(change: dict[str, Any], _: start.Texts) -> str:
    """One line of the validator's ``changes`` in words for the person."""
    action = change.get("action")
    size = size_text(change.get("size") or 0, _)
    what = change.get("system") or change.get("label") or ""
    what = f", {what}" if what else ""
    use = _(USE_TEXT.get(change.get("use"), NOT_USED))
    if action == "erase":
        return _(CHANGE_ERASE).format(name=change.get("name"), size=size, what=what)
    if action == "keep":
        return _(CHANGE_KEEP).format(name=change.get("name"), size=size, what=what)
    if action == "use":
        return _(CHANGE_USE).format(name=change.get("name"), size=size, use=use)
    if action == "create":
        return _(CHANGE_CREATE).format(size=size, use=f": {use}" if change.get("use") else "")
    return _(CHANGE_MANUAL)


def problem_text(problem: dict[str, str], _: start.Texts) -> str:
    text = PROBLEM_TEXT.get(problem.get("code", ""))
    return _(text) if text else problem.get("message", "")


@dataclass
class EditorRow:
    """One row of the partition editor: an existing partition or a new one."""

    use: str | None
    partition: str | None = None
    format: bool = False
    size: int = 0


def editor_rows(plan: dict[str, Any], disk: dict[str, Any]) -> list[EditorRow]:
    """Every partition of the disk with its use from the plan, then the new ones."""
    chosen = (plan.get("disk") or {}).get("partitions") or []
    by_id = {c["partition"]: c for c in chosen if c.get("partition")}
    rows = []
    for part in disk.get("partitions", []):
        c = by_id.get(part["id"])
        rows.append(
            EditorRow(
                c["use"] if c else None,
                part["id"],
                bool(c and c.get("format")),
                part.get("size", 0),
            )
        )
    rows.extend(
        EditorRow(c["use"], None, True, c["size"]) for c in chosen if not c.get("partition")
    )
    return rows


def new_row(rows: list[EditorRow]) -> EditorRow:
    """A new partition for what the layout does not have yet."""
    taken = {row.use for row in rows}
    use = next((u for u in ("system", "efi", "home", "swap") if u not in taken), "home")
    return EditorRow(use, None, True, 0)


def no_table(disk: dict[str, Any], _: start.Texts) -> str | None:
    """Why the editor shows no free space on a disk that holds data without partitions."""
    if disk.get("partitions") or not disk.get("fstype"):
        return None
    words = [_(NO_TABLE)]
    if not disk.get("needs_manual_layout"):
        words.append(_(NO_TABLE_ERASE))
    return " ".join(words)


def editor_suggest(disk: dict[str, Any]) -> list[EditorRow]:
    """The usual layout in the free space: the EFI partition already there, else a new one."""
    rows = [EditorRow(None, p["id"], False, p.get("size", 0)) for p in disk.get("partitions", [])]
    free = disk.get("largest_free", 0)
    efi = next(
        (
            r
            for r, p in zip(rows, disk.get("partitions", []), strict=True)
            if p.get("kind") == "efi"
        ),
        None,
    )
    if efi is not None:
        efi.use = "efi"
    else:
        rows.append(EditorRow("efi", None, True, EFI_SIZE))
        free -= EFI_SIZE
    # Whole GiB, so that the spin button shows exactly what is written. Rounding
    # down must not take it under the minimum the free space still holds: with
    # 40.4 GiB free it offered 39 GiB, which «Save» refused (VM, Build15.30).
    size = max(free // GiB, 0) * GiB
    if size < plans.MIN_SYSTEM <= free:
        size = plans.MIN_SYSTEM
    rows.append(EditorRow("system", None, True, size))
    return rows


def editor_problem(rows: list[EditorRow]) -> str | None:
    """Why a suggested layout cannot be saved: said at once, not only on «Save»."""
    for row in rows:
        if row.use == "system" and row.partition is None and row.size < plans.MIN_SYSTEM:
            return PROBLEM_TEXT["too_small"]
    return None


def editor_partitions(rows: list[EditorRow]) -> list[dict[str, Any]]:
    """The rows as ``disk.partitions``: unused partitions and empty new rows are left out."""
    out: list[dict[str, Any]] = []
    for row in rows:
        if row.use is None:
            continue
        if row.partition is not None:
            fmt = row.format or row.use in ("system", "swap")
            out.append({"use": row.use, "partition": row.partition, "format": fmt})
        elif row.size > 0:
            out.append({"use": row.use, "size": row.size})
    return out


class Wizard:
    """The plan file, the computer and the steps; the window only shows them."""

    def __init__(self, plan_path: Path, machine: machines.Machine, *, stage: str = "alpha"):
        self.plan_path = plan_path
        self.machine = machine
        self.stage = stage
        self._survey: dict[str, Any] | None = None
        self._hardware: dict[str, Any] | None = None
        self.seen: set[str] = set()  # steps the person has looked at

    # reading

    @property
    def plan(self) -> dict[str, Any]:
        return plans.load(self.plan_path)

    def survey(self, *, again: bool = False) -> dict[str, Any]:
        if self._survey is None or again:
            try:
                self._survey = machines.survey(self.machine.disks())
            except machines.MachineError:
                self._survey = {"fingerprint": None, "disks": []}
        return self._survey

    def disks(self) -> list[dict[str, Any]]:
        """The disks Vilna can go on: not the USB stick it runs from."""
        return [d for d in self.survey()["disks"] if not d.get("boot_medium")]

    def computer(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """The hardware and the survey of the disks, for what the disk step says of them."""
        if self._hardware is None:
            try:
                self._hardware = self.machine.hardware()
            except (machines.MachineError, OSError):
                return {}, self.survey()
        return self._hardware, self.survey()

    def target(self) -> dict[str, Any] | None:
        disk_id = (self.plan.get("disk") or {}).get("target")
        return next((d for d in self.disks() if d["id"] == disk_id), None)

    def tpm(self) -> bool:
        if self._hardware is None:
            self._hardware = self.machine.hardware()
        return self._hardware.get("tpm") == 2

    def networks(self) -> list[dict[str, Any]]:
        try:
            return self.machine.networks()
        except machines.MachineError:
            return []

    def wired(self) -> bool:
        return self.machine.wired()

    def keyboards(self) -> list[dict[str, str]]:
        return self.machine.keyboards()

    def ui_locale(self) -> str:
        return (self.plan.get("ui") or {}).get("locale") or "en_US.UTF-8"

    def language_choices(self) -> list[tuple[str, str]]:
        """(locale, own name): the main languages, and the person's own when it is another."""
        rows = [(lang.locale, lang.name) for lang in start.LANGUAGES]
        ui = self.ui_locale()
        if ui not in start.MAIN_LOCALES:
            rows.insert(0, (ui, ui.split(".")[0]))
        return rows

    def chosen_languages(self) -> list[str]:
        loc = self.plan.get("locale") or {}
        return list(loc.get("languages") or [self.ui_locale()])

    def suggested_time(self) -> tuple[str, str]:
        main = self.chosen_languages()[0]
        zone = machines.TIMEZONE_OF.get(main.split(".")[0], "Europe/Brussels")
        loc = self.plan.get("locale") or {}
        return loc.get("timezone") or zone, loc.get("region") or main

    # writing: None when saved, else what to tell the person

    def _change(self, fn, *args: Any, **kwargs: Any) -> str | None:
        plan = self.plan
        try:
            fn(plan, *args, **kwargs)
        except plans.PlanError as e:
            return str(e)
        plans.save(plan, self.plan_path)
        if not isinstance(self.machine, machines.DemoMachine):
            start.follow_time_zone(plan)
        return None

    def set_languages(self, locales: list[str], extra_keyboard: str | None) -> str | None:
        if not locales:
            return CHOOSE
        return self._change(plans.set_languages, locales, keyboards_for(locales, extra_keyboard))

    def set_network(self, mode: str, ssid: str | None = None, secured: bool = False) -> str | None:
        return self._change(plans.set_network, mode, ssid, secured)

    def set_disk(self, target: str, layout: str) -> str | None:
        return self._change(plans.set_disk, target, layout, self.survey())

    def set_partitions(self, rows: list[EditorRow]) -> str | None:
        return self._change(plans.set_partitions, self.survey(), editor_partitions(rows))

    def set_encryption(self, method: str) -> str | None:
        return self._change(plans.set_encryption, method)

    def set_user(self, full_name: str, username: str, hostname: str) -> str | None:
        if not full_name.strip():
            return NAME_NEEDED
        if not plans.full_name_ok(" ".join(full_name.split())):
            return BAD_FULL_NAME
        if not plans.USERNAME_RE.match(username):
            return BAD_USERNAME
        if username in plans.RESERVED_USERS or username.startswith("gloxi-"):
            return TAKEN_USERNAME
        if not plans.HOSTNAME_RE.match(hostname):
            return BAD_HOSTNAME
        return self._change(plans.set_user, full_name, username, hostname)

    def set_time(self, timezone: str, region: str) -> str | None:
        return self._change(plans.set_time, timezone, region)

    def set_crash_reports(self, answer: str | None) -> str | None:
        """The person's own answer (ADR 0018): none is chosen for them."""
        if answer is None:
            return conv.CRASH_NEEDED
        return self._change(plans.set_crash_reports, answer)

    def set_vpn(self, choice: str | None) -> str | None:
        """The person's own choice of a VPN (ADR 0027 section 2): none is chosen for them."""
        if choice is None:
            return VPN_NEEDED
        return self._change(plans.set_vpn, choice)

    def mark_entered(self, which: str) -> None:
        plan = self.plan
        plans.mark_entered(plan, which)
        plans.save(plan, self.plan_path)

    # the end

    def report(self) -> dict[str, Any]:
        survey = self.survey()
        report = plans.validate(self.plan, survey, stage=self.stage)
        # What the plan allows but this version's engine cannot write yet: said
        # here, not after the person confirmed (KLX laptop, 23.11.2026).
        later = layout.problems(self.plan, survey)
        if later:
            report = {**report, "valid": False, "problems": [*report["problems"], *later]}
        return report

    def to_do(self, report: dict[str, Any] | None = None) -> list[dict[str, str]]:
        """What still blocks the plan here; the Sandro screen settles the rest."""
        report = report or self.report()
        rows = [p for p in report["problems"] if p["code"] not in LATER_SCREEN]
        rows += [{"code": "missing", "field": m, "message": m} for m in report["missing"]]
        # The plan may go without it (Gloxi then asks on the first start), but the
        # wizard has the step, so it waits for the person's answer like the rest.
        if not self.done("vpn") and not any(r.get("field") == "privacy.vpn" for r in rows):
            rows.append({"code": "missing", "field": "vpn", "message": "vpn"})
        return rows

    def done(self, key: str) -> bool:
        """Whether a step is decided (the sidebar ticks it)."""
        plan = self.plan
        loc = plan.get("locale") or {}
        disk = plan.get("disk") or {}
        enc = disk.get("encryption") or {}
        user = plan.get("user") or {}
        net = plan.get("network") or {}
        if key == "languages":
            return bool(loc.get("languages") and loc.get("keyboards"))
        if key == "network":
            return bool(net.get("mode")) and net.get("secret") != plans.NEEDED
        if key == "disk":
            if not (disk.get("target") and disk.get("layout")):
                return False
            return disk["layout"] != "manual" or bool(disk.get("partitions"))
        if key == "encryption":
            return (
                enc.get("method") in ("tpm2", "none")
                or (enc.get("method") == "passphrase" and enc.get("passphrase") == plans.ENTERED)
                or (enc.get("method") == "tpm2-pin" and enc.get("pin") == plans.ENTERED)
            )
        if key == "user":
            return bool(user.get("username")) and user.get("password") == plans.ENTERED
        if key == "time":
            return bool(loc.get("timezone") and loc.get("region"))
        if key == "privacy":
            return (plan.get("privacy") or {}).get("crash_reports") in plans.CRASH_REPORTS
        if key == "vpn":
            return (plan.get("privacy") or {}).get("vpn") in plans.VPN_CHOICES
        return not self.to_do()

    def first_open(self) -> str:
        return next((key for key in STEPS if not self.done(key)), "summary")


def section_title(key: str) -> str:
    if key == "vpn":
        return VPN_TITLE
    return SUMMARY if key == "summary" else conv.SECTIONS[key]


def vpn_text(plan: dict[str, Any], _: start.Texts) -> str | None:
    """The VPN choice in words for the summary; None when not chosen yet."""
    answer = VPN_ANSWERS.get(str((plan.get("privacy") or {}).get("vpn")))
    return _(answer[0]) if answer else None


def machine_for(demo: str | None) -> machines.Machine:
    return machines.DemoMachine(demo) if demo else machines.Machine()
