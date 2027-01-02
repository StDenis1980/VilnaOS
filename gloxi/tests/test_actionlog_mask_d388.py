# SPDX-License-Identifier: GPL-3.0-or-later
"""D388: mask personal data in the reason before writing an action log entry.

Every value here is invented or a standard test value. Nothing uses the network
or the real state folder.
"""

from __future__ import annotations

import json
import stat

import pytest
from privacy_gateway.detectors import iban_ok, luhn_ok

from gloxi import actionlog_mask
from gloxi.actionlog import KEEP, MAX_WHAT, Action, ActionLog
from gloxi.actionlog_mask import ENABLE_ENV, mask_reason
from gloxi.actions_flow import ActionsFlow

NOW = 1_800_000_000.0

EMAIL = "mira" + "." + "demo" + "@" + "example" + "." + "com"
PHONE = "+" + "1 202-555-" + "0143"
IBAN = " ".join(["ES82", "0000", "0000", "0000", "0000", "0000"])
OTHER_IBAN = "-".join(["DE36", "0000", "0000", "0000", "0000", "00"])
CARD = "4111" + "1111" + "1111" + "1111"
BAD_IBAN = " ".join(["ES00", "0000", "0000", "0000", "0000", "0000"])
BAD_CARD = CARD[:-1] + "2"

POSITIVE = [
    (EMAIL, "[EMAIL]"),
    ("demo" + "@" + "sub.example" + ".org", "[EMAIL]"),
    (PHONE, "[PHONE]"),
    ("+" + "34 600 000 " + "111", "[PHONE]"),
    ("+" + "380 (50) 000-" + "00-00", "[PHONE]"),
    ("(202) " + "555-" + "0143", "[PHONE]"),
    ("050 " + "000 00 " + "00", "[PHONE]"),
    ("0034 " + "600 000 " + "111", "[PHONE]"),
    (IBAN, "[IBAN]"),
    (IBAN.replace(" ", "").lower(), "[IBAN]"),
    (OTHER_IBAN, "[IBAN]"),
    (CARD, "[CARD]"),
    (" ".join(CARD[i : i + 4] for i in range(0, 16, 4)), "[CARD]"),
    ("-".join(["5555", "5555", "5555", "4444"]), "[CARD]"),
    (" ".join(["3782", "822463", "10005"]), "[CARD]"),
    (".".join(CARD[i : i + 4] for i in range(0, 16, 4)), "[CARD]"),
]

# Ordinary text that must stay exactly as it is. These examples were used while
# writing the exclusions for labelled identifiers.
NEGATIVE = [
    "Move the meeting to 2027-01-05",
    "Restore files from 05/01/2027 10:20:30",
    "Copy the report of 2027-01-05T10:20:30Z",
    "Update to version 2.10.3",
    "Install release v2027.1.15",
    "Open order ORD-2027-004521",
    "Find invoice 2027-000184",
    "Save serial AB12 3456 7890 1234",
    "Store values 10 20 30 40 50 60",
    "Order number: 1234567890",
    "Pay 1 234 567 890 EUR",
    "Record 99.95 EUR",
    "Record -450,00 UAH",
    "Delete 12 files",
    "Call extension 123",
    "Use 0",
    "Set @home as the label",
    "Check " + BAD_IBAN,
    "Check " + BAD_CARD,
    "Check " + " ".join(BAD_CARD[i : i + 4] for i in range(0, 16, 4)),
    "Reference 0000 0000 0000 0000",
    "[EMAIL] [PHONE] [IBAN] [CARD]",
]

# Written after the rules were finished and not used to change them.
HELDOUT = [
    "Book the hall on 2027-06-18",
    "Move the reminder to 18.06.27",
    "Compare backups 2027-06-01 08:00 and 2027-06-02 08:00",
    "Remove entries older than 30/06/2026",
    "Upgrade the editor from 8.4.1 to 8.4.10",
    "Install kernel 6.18.2-1",
    "Use build 202706171200",
    "Revert commit 1234567",
    "Close order ORD-2027-118844",
    "Update order # 7654321987",
    "Print invoice: 2027-009871",
    "Register serial ZX99 8765 4321 0987",
    "Cancel tracking 9876543210987",
    "Pay 2 500 000 000 UAH",
    "Set the limit to 1,000,000.50",
    "Add a discount of 15%",
    "Save reading -0.000123",
    "Copy 7 photos",
    "Delete item 42",
    "Call the printer queue 3",
    "Measure 30 40 50 60 70 80 values",
    "Record values: 21 22 23 24 25 26",
    "Resize to 3840 x 2160",
    "Connect to 198.51.100.20:443",
    "Compute 1000 + 2000 + 3000",
    "Free inode 4294967295",
    "Mark @archived in the note",
    "Rename the tag to release@next",
    "Перенести файл у теку за 2027-04-03",
    "Закрити замовлення 2027-556677",
    "Змінити гучність до 20",
    "Actualizar el paquete a 1.9.12",
    "Revisar factura 2027-445566",
    "Guardar 1.250,75 EUR",
    "Store identifier XX99 1111 2222 3333",
    "Check digits " + CARD[:-1] + "3",
    "Wait 120 seconds",
    "Start at timestamp 1810000000",
    "Use palette 255 128 64",
    "Create 100 folders with 20 files",
]


class NoTools:
    actions = None


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    monkeypatch.delenv(ENABLE_ENV, raising=False)


@pytest.fixture
def log(tmp_path):
    return ActionLog(tmp_path / "state" / "actions.jsonl", clock=lambda: NOW)


def note(log, reason, action_id="a1"):
    answer = {
        "action_id": action_id,
        "decision": "allowed",
        "code": "allowed",
        "result": {"backup_id": "b1"},
    }
    return log.note("mail", "send", reason, answer, "R3")


def visible(log):
    return "".join(ActionsFlow(NoTools(), log, now=lambda: NOW).run("What did you do?"))


def write_old(log, records, ensure_ascii=False):
    log.path.parent.mkdir(parents=True, exist_ok=True)
    data = "".join(json.dumps(r, ensure_ascii=ensure_ascii) + "\n" for r in records)
    log.path.write_text(data, encoding="utf-8")
    return log.path.read_bytes()


def old(what, action_id):
    return {
        "t": int(NOW),
        "program": "mail",
        "op": "send",
        "what": what,
        "id": action_id,
        "undo": True,
    }


@pytest.mark.parametrize(("value", "label"), POSITIVE)
def test_each_kind_is_replaced_and_the_surrounding_text_stays(value, label):
    text = f"Send ({value}), then archive."
    masked = mask_reason(text)
    assert value not in masked
    assert masked == f"Send ({label}), then archive."
    assert mask_reason(masked) == masked


def test_the_test_values_have_the_intended_checksums():
    assert iban_ok(IBAN) and iban_ok(OTHER_IBAN) and luhn_ok(CARD)
    assert not iban_ok(BAD_IBAN) and not luhn_ok(BAD_CARD)


@pytest.mark.parametrize("text", NEGATIVE)
def test_ordinary_text_is_not_masked(text):
    assert mask_reason(text) == text


def test_several_values_in_one_reason():
    text = f"{EMAIL}; {PHONE}; {IBAN}; {CARD}; {EMAIL}"
    assert mask_reason(text) == "[EMAIL]; [PHONE]; [IBAN]; [CARD]; [EMAIL]"


@pytest.mark.parametrize(
    "text",
    [
        f"order {PHONE}",
        f"order 123, call {PHONE}",
        f"invoice {CARD}",
        f"order {IBAN}",
        f"phone-{'050' + '00000' + '00'}",
        f"ORD-(202) 555-{'0143'}",
    ],
)
def test_an_identifier_label_does_not_expose_other_or_explicit_personal_data(text):
    masked = mask_reason(text)
    assert masked != text
    assert any(label in masked for label in actionlog_mask.LABELS)


def test_labelled_local_phone_is_masked():
    assert mask_reason("tel: " + "600 " + "000 " + "111") == "tel: [PHONE]"


def test_a_card_in_an_arithmetic_expression_is_masked():
    assert mask_reason(f"{CARD} + 1") == "[CARD] + 1"


@pytest.mark.parametrize("mark", ["\u200b", "\u00ad", "\u202e"])
def test_invisible_characters_inside_a_value_do_not_prevent_masking(mark):
    hidden = EMAIL[:3] + mark + EMAIL[3:]
    assert mask_reason(f"{mark}Write to {hidden} now") == f"{mark}Write to [EMAIL] now"


def test_full_width_characters_are_masked():
    wide = "".join(chr(0xFF10 + int(c)) for c in CARD)
    assert mask_reason("Use " + wide) == "Use [CARD]"


@pytest.mark.parametrize(
    ("flag", "expected"),
    [
        (None, False),
        ("", False),
        ("0", False),
        ("false", False),
        ("off", False),
        ("unexpected", False),
        ("1", True),
        ("true", True),
    ],
)
def test_masking_is_off_unless_the_flag_is_on(monkeypatch, flag, expected):
    if flag is not None:
        monkeypatch.setenv(ENABLE_ENV, flag)
    assert actionlog_mask.enabled() is expected


@pytest.mark.parametrize("value", [EMAIL, PHONE, IBAN, CARD])
def test_masking_happens_before_the_length_limit(value):
    prefix = "y" * (MAX_WHAT - len(value) // 2 - 1) + " "
    text = prefix + value + " end"
    assert value[:3] in text[:MAX_WHAT]
    stored = actionlog_mask.stored_reason(text, MAX_WHAT)
    assert len(stored) <= MAX_WHAT
    assert value[:3] not in stored
    assert stored.startswith(prefix)


@pytest.mark.parametrize("limit", range(5, 12))
def test_cutting_does_not_leave_half_of_a_label(limit):
    stored = actionlog_mask.stored_reason(f"Send {EMAIL} later", limit)
    tail = stored[len("Send ") :]
    assert "[" not in tail or tail.startswith("[EMAIL]")
    assert len(stored) <= limit


@pytest.mark.parametrize(("value", "label"), [(EMAIL, "[EMAIL]"), (IBAN, "[IBAN]")])
def test_line_breaks_are_normalised_before_masking(value, label):
    assert actionlog_mask.stored_reason(f"  Send\n\t{value}\r\n now ", MAX_WHAT) == (
        f"Send {label} now"
    )


def test_an_iban_split_by_a_line_break_is_masked():
    assert actionlog_mask.stored_reason(IBAN.replace(" ", "\n"), MAX_WHAT) == "[IBAN]"


def test_without_the_flag_new_entries_are_written_as_before(log):
    assert note(log, f"Send to {EMAIL}")
    assert log.recent()[0].what == f"Send to {EMAIL}"


@pytest.mark.parametrize("flag", ["0", "1"])
@pytest.mark.parametrize("ensure_ascii", [False, True])
def test_an_old_unmasked_log_is_read_correctly(log, monkeypatch, flag, ensure_ascii):
    monkeypatch.setenv(ENABLE_ENV, flag)
    reasons = [f"Надіслати до {v}" for v in (EMAIL, PHONE, IBAN, CARD)]
    records = [old(reason, f"old{i}") for i, reason in enumerate(reasons)]
    records.append({"undone": "old0"})
    original = write_old(log, records, ensure_ascii)

    entries = log.recent(20)
    assert entries == [
        Action(float(NOW), "mail", "send", reasons[i], f"old{i}", True, i == 0)
        for i in reversed(range(4))
    ]
    assert log.last_undoable().action_id == "old3"
    shown = visible(log)
    for reason in reasons:
        assert reason in shown
    assert log.path.read_bytes() == original

    assert note(log, f"New message to {EMAIL}", "new1")
    assert log.path.read_bytes().startswith(original)
    assert [a.what for a in log.recent(20)][1:] == list(reversed(reasons))
    assert log.last_undoable().action_id == "new1"
    assert log.mark_undone("new1")
    assert log.last_undoable().action_id == "old3"


def test_old_entries_survive_rotation_when_masking_is_on(log, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    records = [old(f"Old {i} {EMAIL}", f"old{i}") for i in range(KEEP * 2)]
    write_old(log, records)
    assert note(log, f"New {EMAIL}", "new1")
    entries = log.recent(KEEP)
    assert len(entries) == KEEP
    assert entries[1].what == records[-1]["what"]
    assert entries[-1].action_id == records[-KEEP + 1]["id"]


def test_an_old_log_without_a_final_newline_is_kept(log, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    write_old(log, [old(f"Old {PHONE}", "old1")])
    log.path.write_bytes(log.path.read_bytes().rstrip(b"\n"))
    assert note(log, "Move two files", "new1")
    assert [a.what for a in log.recent()] == ["Move two files", f"Old {PHONE}"]


@pytest.mark.parametrize("value", [EMAIL, PHONE, IBAN, CARD])
def test_the_log_masks_reason_before_writing(log, monkeypatch, value):
    monkeypatch.setenv(ENABLE_ENV, "1")
    assert note(log, f"Send to {value}")
    raw = log.path.read_text(encoding="utf-8")
    assert value not in raw
    assert value not in visible(log)
    [entry] = log.recent()
    assert entry.what in {f"Send to {label}" for label in actionlog_mask.LABELS}
    assert entry.action_id == "a1" and entry.undoable
    assert stat.S_IMODE(log.path.stat().st_mode) == 0o600


def test_a_masking_failure_keeps_the_action_but_not_the_reason(log, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")

    def fail(text):
        raise ValueError("invented failure")

    monkeypatch.setattr(actionlog_mask, "mask_reason", fail)
    assert note(log, f"Send to {EMAIL}")
    assert EMAIL not in log.path.read_text(encoding="utf-8")
    [entry] = log.recent()
    assert entry.what == actionlog_mask.HIDDEN and entry.action_id == "a1"


def test_a_gateway_input_limit_does_not_write_the_reason(log, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    monkeypatch.setenv("VILNA_PRIVACY_INPUT_LIMIT", "1")
    monkeypatch.setenv("VILNA_PRIVACY_MAX_INPUT_BYTES", "10")
    assert note(log, f"Send to {EMAIL}")
    assert log.recent()[0].what == actionlog_mask.HIDDEN


def test_ordinary_reason_is_stored_unchanged_when_masking_is_on(log, monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    assert note(log, NEGATIVE[0])
    assert note(log, "r" * 1000, "a2")
    assert [a.what for a in log.recent()] == ["r" * MAX_WHAT, NEGATIVE[0]]
