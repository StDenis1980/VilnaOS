# SPDX-License-Identifier: GPL-3.0-or-later
"""Irreversible masking of personal data in the reason of an action log entry.

Detection and checksums come from the privacy gateway (Apache-2.0), which is
already a dependency of Gloxi. No mapping back to the original values is kept.
Off unless GLOXI_ACTION_LOG_MASK=1.
"""

from __future__ import annotations

import os
import re

ENABLE_ENV = "GLOXI_ACTION_LOG_MASK"
HIDDEN = "[HIDDEN]"
LABELS = ("[EMAIL]", "[PHONE]", "[IBAN]", "[CARD]")

# Labels immediately before a number that identify an ordinary record.
_ID_LABEL = (
    r"orders?|invoices?|serial(?:\s+(?:no\.?|number))?|tracking(?:\s+number)?|"
    r"замовлення|серійний\s+номер|pedido|factura|número\s+de\s+serie"
)
_ID_BEFORE = re.compile(
    rf"(?i)(?<!\w)(?:{_ID_LABEL})\s*(?:(?:no\.?|number|nr\.?)\s*)?[:#№=]?\s*"
    r"(?:[A-Z]{1,6}(?:\d{1,4})?[ -])?$"
)
_LIST_LABEL = re.compile(
    r"(?i)(?<!\w)(?:values|list of numbers|значення|список чисел|valores)\s*[:=]?\s*$"
)
_SHORT_LIST = re.compile(r"[1-9]\d?(?: \d{1,2}){3,}")


def enabled() -> bool:
    return os.environ.get(ENABLE_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _ordinary_number(text: str, start: int, end: int) -> bool:
    """Whether a number found as a phone is explicitly an ordinary identifier or list."""
    value = text[start:end]
    if value.startswith(("+", "00")):
        return False
    before = text[max(0, start - 60) : start]
    if _ID_BEFORE.search(before):
        return True
    return bool(_LIST_LABEL.search(before) and _SHORT_LIST.fullmatch(value))


def mask_reason(text: str) -> str:
    """Replace emails, phones, valid IBANs and valid card numbers with fixed labels."""
    from privacy_gateway import Kind, detect
    from privacy_gateway.detectors import RULES, plain

    flat, index = plain(text)
    forward = [len(flat)] * (len(text) + 1)
    for i, original in enumerate(index):
        forward[original] = i
    for i in range(len(text) - 1, -1, -1):
        if forward[i] == len(flat):
            # An invisible character: use the position of the next visible one.
            forward[i] = forward[i + 1]

    spans: list[tuple[int, int, str]] = []
    kinds = (Kind.EMAIL, Kind.IBAN, Kind.CARD, Kind.PHONE)
    for finding in detect(text, kinds):
        if finding.kind == Kind.PHONE and _ordinary_number(
            flat, forward[finding.start], min(len(flat), forward[finding.end - 1] + 1)
        ):
            continue
        start = finding.start
        # Keep a parenthesis that belongs to the surrounding text: "(050 ...)".
        if (
            finding.kind == Kind.PHONE
            and finding.value.startswith("(")
            and ")" not in finding.value
        ):
            start += 1
        spans.append((start, finding.end, finding.kind.value))

    # The gateway leaves numbers in arithmetic expressions alone, which is useful
    # for a conversation but not for a persistent log: a valid card is hidden here.
    for rule in RULES:
        if rule.kind == Kind.CARD:
            for start, end in rule.find(flat):
                spans.append((index[start], index[end - 1] + 1, Kind.CARD.value))

    # Earlier findings first; prefer the longer one when two start together.
    spans.sort(key=lambda s: (s[0], -s[1]))
    merged: list[tuple[int, int, str]] = []
    for start, end, kind in spans:
        if merged and start < merged[-1][1]:
            previous_start, previous_end, previous_kind = merged[-1]
            merged[-1] = (previous_start, max(previous_end, end), previous_kind)
        else:
            merged.append((start, end, kind))

    out: list[str] = []
    pos = 0
    for start, end, kind in merged:
        out.append(text[pos:start])
        out.append(f"[{kind}]")
        pos = end
    out.append(text[pos:])
    return "".join(out)


def stored_reason(reason: str, limit: int) -> str:
    """Mask before cutting, so that no beginning of a personal value is left.

    If masking fails, keep the action (and its undo id) but none of the reason.
    """
    text = " ".join(reason.split())
    try:
        masked = mask_reason(text)
    except Exception:
        return HIDDEN
    if len(masked) <= limit:
        return masked
    cut = masked[:limit]
    opening = cut.rfind("[")
    if opening != -1:
        for label in LABELS:
            if masked[opening : opening + len(label)] == label and opening + len(label) > limit:
                return cut[:opening]
    return cut
