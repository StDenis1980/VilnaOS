# SPDX-License-Identifier: GPL-3.0-or-later
"""The Sandro confirmation screen, without GTK: what it checks, shows and sets.

image/docs/installer.md, 1.4 and step 12. Writing to a disk is an R4 action
(sandro/docs/permissions.md): it is confirmed every time, with the exact
changes shown, and only by real input. So:

- The screen is **its own process** (``vilna-installer-confirm``, the
  window in ``confirm_window``), started by the installer after «Check and
  confirm the plan» in the conversation or at the end of the classic wizard.
  Gloxi has no tool that reaches it; its text is made from the plan and a
  fresh survey of the disks (``summary``), never by the model.
- It **looks at the disks again** and runs the validator itself; a plan
  made for disks that changed meanwhile cannot be confirmed.
- With encryption it shows the **recovery key**, what its loss costs, and
  ways to keep it (by hand, a USB stick, a QR code for a phone:
  ``keysave``). The person types two groups of it back, picked at random,
  and ticks that it is saved; only then ``recovery_key_acknowledged``.
- When something is erased, the person ticks that they understand; the
  install button wakes up only after ``ARM_SECONDS``, so a double click on
  «Check and confirm» cannot press it.
- The install button counts only a real press, from the keyboard or the
  pointer (``real_input``), not one sent over accessibility (AT-SPI); the key
  is drawn on the screen and not given to accessibility software, and is
  read aloud, shown as a QR code or written to a stick only on a real press
  (``speech``). docs/adr/0029.
- Only then it sets ``confirmed_by_user`` and answers on its standard output
  with one JSON line: ``{"answer": "confirmed", "plan_sha256": …,
  "recovery_key": …}`` (or ``{"answer": "back"}``). The installer keeps the
  key in its ``Vault`` for the engine; the engine installs only a plan whose
  SHA-256 is the confirmed one.

The installer calls ``command()`` and ``parse()``; the conversation and the
classic wizard do it the same way (``confirm_window.ask``).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vilna_mcp_installer import machine as machines
from vilna_mcp_installer import plan as plans

from vilna_installer import encryption, layout, precheck, start, summary

ARM_SECONDS = 3
# How many groups of the recovery key the person types back, picked at random
# each time, so a copy that is right only at one end does not pass.
CHECK_GROUPS = 2

# Texts of the screen (msgids of locale/*.po).
SANDRO = "Sandro"
TITLE = "Confirm the installation"
LEAD = (
    "Check what will happen. Nothing has changed on the disks yet; after you confirm, "
    "Vilna is installed and this cannot be undone."
)
DISKS = "What happens to the disks"
PLAN_HEAD = "The plan"
PROBLEMS_HEAD = "What has to be fixed first"
PROBLEMS_LEAD = "The plan cannot be installed yet. Go back and change it:"
WARNINGS_HEAD = "Note"
KEY_HEAD = "Recovery key"
# What the key is for depends on how the disk opens: with TPM alone there is no
# passphrase to forget (the TPM screen said so, VM Build15.30).
KEY_LEAD_TPM = (
    "Write this key down or take a photo of it, and keep it away from the computer. You "
    "need it if the disk does not open by itself: after a change of the hardware or of "
    "Secure Boot. Nobody else has it, not even Vilna."
)
KEY_LEAD_PIN = (
    "Write this key down or take a photo of it, and keep it away from the computer. You "
    "need it if the disk does not open by itself: after a change of the hardware or of "
    "Secure Boot, or when you forget the start PIN. Nobody else has it, not even Vilna."
)
KEY_LEAD_PASSPHRASE = (
    "Write this key down or take a photo of it, and keep it away from the computer. You "
    "need it if you forget the passphrase. Nobody else has it, not even Vilna."
)
KEY_LEADS = {"tpm2": KEY_LEAD_TPM, "tpm2-pin": KEY_LEAD_PIN, "passphrase": KEY_LEAD_PASSPHRASE}
KEY_LOSS = (
    "The disk is encrypted. Without this key, if the disk does not open any other way, nobody "
    "can get your files back: not you and not Vilna."
)
KEY_SAVE = (
    "Save it in two places if you can. Do not keep the only copy on this computer, in its bag "
    "or in a password manager on this computer."
)
KEY_EXACT = (
    "The key is typed with the dashes, exactly as shown. The small numbers are not part of it."
)
KEY_USB = "Save to a USB stick"
KEY_QR = "Show as a QR code for a phone"
KEY_QR_HIDE = "Hide the QR code"
KEY_QR_NAME = "QR code of the recovery key, for the camera of a phone"
USB_NONE = "No USB stick to save to. Plug one in, wait a few seconds and press the button again."
USB_MANY = "There is more than one USB stick. Leave only the one for the key and press again."
USB_SAVED = "Saved to the stick “{name}” as {file}. Keep the stick away from the computer."
USB_FAILED = "The key could not be saved to this stick. Try another one."
USB_OUT = "Take the USB stick with the key out first, then press «{button}» again."
# Written into the file on the stick, above the key.
USB_HEADING = (
    "Vilna disk recovery key. When the computer asks for it at start, type it with the dashes:"
)
KEY_TYPE = "To show that you copied it right, type groups {first} and {second} (8 letters each):"
KEY_FIELD = "Group {n} of the recovery key"
KEY_WRONG = "Group {n} does not match. Look at the key again."
KEY_OK = "Right. Both groups match."
KEY_TICK = "I saved the key, and not only on this computer"
KEY_SPOKEN = "Recovery key, letter by letter: {key}"
# The key is drawn, not given to accessibility software (ADR 0029).
KEY_HIDDEN = (
    "Recovery key. It is only drawn on the screen, so that other programs cannot read it. "
    "Press «Read the key aloud» to hear it."
)
KEY_ALOUD = "Read the key aloud"
UNDERSTAND = "I understand that everything on {disk} is erased"
UNDERSTAND_NO_DISK = "I understand that the partitions marked above are erased"
# A manual layout never erases the whole disk: the tick names each partition.
ONLY_ERASED = "I understand that only these are erased: {erased}"
ERASED_AND_KEPT = "I understand that only these are erased: {erased}. These stay: {kept}"
BACK = "Back to the plan"
INSTALL = "Erase and install"
INSTALL_KEEP = "Install"
WAIT = "Read the changes first…"
CHANGED = "The disks changed while this screen was open. Go back and choose the disk again."
FROM_SANDRO = "This screen is shown by Sandro, not by Gloxi. Gloxi cannot press its buttons."
NOT_REAL = (
    "Press the button yourself, with the keyboard or the mouse: Sandro does not take presses "
    "from other programs."
)

TEXTS = (
    SANDRO,
    TITLE,
    LEAD,
    DISKS,
    PLAN_HEAD,
    PROBLEMS_HEAD,
    PROBLEMS_LEAD,
    WARNINGS_HEAD,
    KEY_HEAD,
    KEY_LEAD_TPM,
    KEY_LEAD_PIN,
    KEY_LEAD_PASSPHRASE,
    KEY_LOSS,
    KEY_SAVE,
    KEY_EXACT,
    KEY_USB,
    KEY_QR,
    KEY_QR_HIDE,
    KEY_QR_NAME,
    USB_NONE,
    USB_MANY,
    USB_SAVED,
    USB_FAILED,
    USB_OUT,
    USB_HEADING,
    KEY_TYPE,
    KEY_FIELD,
    KEY_WRONG,
    KEY_OK,
    KEY_TICK,
    KEY_SPOKEN,
    KEY_HIDDEN,
    KEY_ALOUD,
    UNDERSTAND,
    UNDERSTAND_NO_DISK,
    ONLY_ERASED,
    ERASED_AND_KEPT,
    BACK,
    INSTALL,
    INSTALL_KEEP,
    WAIT,
    CHANGED,
    FROM_SANDRO,
    NOT_REAL,
)


def tick_label(s: summary.Summary, _: summary.Texts) -> str:
    """What the person ticks before anything is erased."""
    if not any(c.action == "manual" for c in s.changes):
        return _(UNDERSTAND).format(disk=s.disk) if s.disk else _(UNDERSTAND_NO_DISK)
    erased = "; ".join(c.what for c in s.changes if c.loses_data)
    kept = "; ".join(c.what for c in s.changes if c.what and not c.loses_data)
    if not kept:
        return _(ONLY_ERASED).format(erased=erased)
    return _(ERASED_AND_KEPT).format(erased=erased, kept=kept)


@dataclass(frozen=True)
class Outcome:
    confirmed: bool
    plan_sha256: str | None = None
    recovery_key: str | None = None


def machine_for(demo: str | None) -> machines.Machine:
    return machines.DemoMachine(demo) if demo else machines.Machine()


def key_lead(plan: dict[str, Any]) -> str:
    """What the recovery key is for, for the plan's way of opening the disk."""
    enc = (plan.get("disk") or {}).get("encryption") or {}
    return KEY_LEADS.get(enc.get("method"), KEY_LEAD_PASSPHRASE)


def pick_groups(count: int = 8) -> tuple[int, ...]:
    """Which groups of the key to ask for (counted from 0), in reading order."""
    return tuple(sorted(secrets.SystemRandom().sample(range(count), CHECK_GROUPS)))


def encrypted(plan: dict[str, Any]) -> bool:
    enc = (plan.get("disk") or {}).get("encryption") or {}
    return enc.get("method") in plans.ENCRYPTION and enc.get("method") != "none"


@dataclass
class Check:
    """Everything the screen shows, from the plan file and the disks as they are now."""

    plan: dict[str, Any]
    survey: dict[str, Any]
    report: dict[str, Any]
    summary: summary.Summary


def check(
    plan_path: Path,
    machine: machines.Machine,
    texts: summary.Texts,
    *,
    stage: str = "alpha",
    tpm: bool | None = True,
) -> Check:
    """Read the plan, survey the disks, validate; ``tpm`` from ``encryption.tpm_can_seal``."""
    plan = plans.load(plan_path)
    try:
        survey = machines.survey(machine.disks())
    except machines.MachineError:
        survey = {"fingerprint": None, "disks": []}
    report = plans.validate(plan, survey, stage=stage)
    extra = []
    method = ((plan.get("disk") or {}).get("encryption") or {}).get("method")
    if method in plans.TPM_METHODS and tpm is False:
        extra.append({"code": "no_tpm", "field": "disk.encryption.method"})
    extra += layout.problems(plan, survey)
    try:
        hardware = machine.hardware()
    except (machines.MachineError, OSError):
        hardware = {}
    if hardware.get("uefi") is False:
        extra.append({"code": "no_uefi", "field": "disk"})
    report["warnings"] = [*report["warnings"], *summary.secure_boot_warnings(hardware)]
    shown = summary.summarize(plan, report, survey, texts, extra_problems=extra)
    computer = precheck.check(hardware, survey, plan, texts)
    # Said once: the section about the computer leaves to the lists only what they lack.
    said = {item.text for item in computer}
    if any(p.get("encrypted") == "bitlocker" for p in _target_partitions(plan, survey)):
        said.add(summary.problem_text({"code": "bitlocker_recovery_key"}, texts))
    shown.warnings = [w for w in shown.warnings if w not in said]
    shown.computer = [item for item in computer if item.text not in shown.problems]
    return Check(plan, survey, report, shown)


def _target_partitions(plan: dict[str, Any], survey: dict[str, Any]) -> list[dict[str, Any]]:
    target = (plan.get("disk") or {}).get("target")
    for disk in survey.get("disks") or []:
        if disk.get("id") == target:
            return disk.get("partitions") or []
    return []


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class NotConfirmed(Exception):
    """The plan or the disks changed, or the plan is not valid: the screen says what."""


def confirm(
    plan_path: Path,
    machine: machines.Machine,
    *,
    seen: dict[str, Any],
    key_typed_back: bool,
    stage: str = "alpha",
) -> str:
    """Mark the plan the person saw as confirmed; returns the SHA-256 of the file.

    ``seen`` is the plan as the screen showed it: if the file changed since
    (the conversation is still running beside it), nothing is confirmed.
    """
    plan = plans.load(plan_path)
    if _without_marks(plan) != _without_marks(seen):
        raise NotConfirmed("the plan changed while the screen was open")
    if encrypted(plan):
        if not key_typed_back:
            raise NotConfirmed("the recovery key was not typed back")
        plans.acknowledge_recovery_key(plan)
    plan["confirmed_by_user"] = True
    survey = machines.survey(machine.disks())
    report = plans.validate(plan, survey, stage=stage)
    if report["problems"] or report["missing"]:
        codes = [p["code"] for p in report["problems"]] + report["missing"]
        raise NotConfirmed(f"the plan is not valid now: {', '.join(codes)}")
    plans.save(plan, plan_path)
    return sha256(plan_path)


def _without_marks(plan: dict[str, Any]) -> dict[str, Any]:
    """The plan without what only this screen sets."""
    out = json.loads(json.dumps(plan))
    out.pop("confirmed_by_user", None)
    enc = (out.get("disk") or {}).get("encryption")
    if isinstance(enc, dict):
        enc.pop("recovery_key_acknowledged", None)
    return out


# --- between the installer and the screen ---------------------------------------


def command(
    plan_path: Path,
    *,
    demo: str | None = None,
    window: bool = False,
    stage: str = "alpha",
) -> list[str]:
    """How the installer starts the screen: the same Python, its own process."""
    argv = [sys.executable, "-m", "vilna_installer.confirm_window", "--plan", str(plan_path)]
    if demo:
        argv += ["--demo", demo]
    if window:
        argv.append("--window")
    if stage != "alpha":
        argv += ["--stage", stage]
    return argv


def answer(outcome: Outcome) -> str:
    """The one line the screen prints for the installer."""
    if not outcome.confirmed:
        back: dict[str, Any] = {"answer": "back"}
        if outcome.recovery_key:
            back["recovery_key"] = outcome.recovery_key
        return json.dumps(back)
    return json.dumps(
        {
            "answer": "confirmed",
            "plan_sha256": outcome.plan_sha256,
            "recovery_key": outcome.recovery_key,
        }
    )


def parse(stdout: str) -> Outcome:
    """The screen's answer; anything else (it crashed, it was closed) means «back»."""
    for line in reversed((stdout or "").strip().splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        key = data.get("recovery_key")
        if key is not None and (not isinstance(key, str) or not encryption.RECOVERY_RE.match(key)):
            key = None
        if data.get("answer") != "confirmed":
            return Outcome(False, recovery_key=key)
        digest = data.get("plan_sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            return Outcome(False)
        if key is None and data.get("recovery_key") is not None:
            return Outcome(False)
        return Outcome(True, digest, key)
    return Outcome(False)


def texts_for(plan: dict[str, Any]) -> start.Texts:
    code = (plan.get("ui") or {}).get("language", "en")
    return start.Texts(code if code in start.CODES else "en")
