# SPDX-License-Identifier: GPL-3.0-or-later
"""D255: actionlog.py under damaged, forged and concurrent writes, and personal data.

The neighbouring ``test_actions_flow.py`` already checks that a change that went
through is kept, that reads, denials and failures are not, that arguments and
results are not stored, that the file is private (0600) and that one line that
is not JSON does not hide the other lines. These tests do not repeat that. They
add:

* damaged files: a half-written last line, a missing last newline, trailing
  garbage, NUL bytes, bytes that are not UTF-8, a byte order mark, very long
  lines, JSON nested too deeply, timestamps that are not a time;
* forged entries: fields changed in place, extra fields, ``undone`` markers,
  line breaks that ``str.splitlines`` sees but JSONL does not (U+2028, U+0085,
  CR ...), BiDi and control characters, a symbolic link, a hard link or a FIFO
  at the log path;
* rotation: the log is meant to keep at most ``KEEP * 2`` lines (``_trim``),
  also when the disk is full or the file is read-only;
* concurrent writes from threads and from processes;
* personal data in the reason, the results and the arguments.

Every name, address, number and token below is invented and built from pieces.
Nothing touches the network, the real state folder or anything outside
``tmp_path``.
"""

from __future__ import annotations

import errno
import json
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from gloxi import actionlog
from gloxi.actionlog import KEEP, ActionLog
from gloxi.actions_flow import ActionsFlow

NOW = 1_800_000_000.0
POSIX = os.name == "posix"
NOT_ROOT = not hasattr(os, "geteuid") or os.geteuid() != 0
SRC = str(Path(actionlog.__file__).resolve().parents[1])

# Characters that str.splitlines() treats as a line end but JSON Lines does not.
SPLIT_CHARS = ["\u2028", "\u2029", "\x85", "\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e"]


def answer(action_id="abc123", result=None, decision="allowed", code="allowed"):
    return {"action_id": action_id, "decision": decision, "code": code, "result": result}


def change(action_id="abc123"):
    return answer(action_id, {"backup_id": "b1"})


@pytest.fixture
def log(tmp_path):
    return ActionLog(tmp_path / "state" / "actions.jsonl", clock=lambda: NOW)


class NoTools:
    actions = None

    def undo(self, action_id):  # pragma: no cover - never called by the list
        raise AssertionError("the list must not undo anything")


def shown(log, text="What did you do?"):
    return "".join(ActionsFlow(NoTools(), log, now=lambda: NOW).run(text))


def lines_of(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").split("\n")[:-1]


def parsed(path: Path) -> list[dict]:
    return [json.loads(line) for line in lines_of(path)]


def raw_record(what, action_id, **extra):
    rec = {
        "t": int(NOW),
        "program": "files",
        "op": "move",
        "what": what,
        "id": action_id,
        "undo": True,
    }
    rec.update(extra)
    return json.dumps(rec, ensure_ascii=False)


def fill(log, count, prefix="w"):
    for i in range(count):
        assert log.note("files", "move", f"{prefix}{i}", change(f"a{i}"), "R2")


def run_child(code, *args, timeout=30):
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC
    return subprocess.run(
        [sys.executable, "-c", code, *map(str, args)],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


# --------------------------------------------------------------------------
# Damaged files: truncated, half-written, garbage, bytes that are not text
# --------------------------------------------------------------------------


def test_a_missing_or_empty_file_is_an_empty_list(log):
    assert log.recent() == [] and log.last_undoable() is None
    log.path.parent.mkdir(parents=True)
    log.path.write_bytes(b"")
    assert log.recent() == [] and log.last_undoable() is None


def test_a_half_written_last_line_is_skipped_and_the_rest_is_kept(log):
    fill(log, 2)
    with log.path.open("a", encoding="utf-8") as f:
        f.write('{"t": 1, "program": "files", "op": "mo')
    assert [a.what for a in log.recent()] == ["w1", "w0"]


def test_a_half_written_last_line_without_newline_swallows_the_next_record(log):
    """A crash or a full disk can leave a line without its newline."""
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("a", encoding="utf-8") as f:
        f.write('{"t": 1, "program": "fi')
    assert log.note("files", "move", "two", change("a2"), "R2")
    kept = [a.what for a in log.recent()]
    assert "one" in kept and "two" not in kept


@pytest.mark.xfail(
    strict=True,
    reason="a last line without its newline is glued to the next record, so the next "
    "record is lost as well (_append never checks or repairs the end of the file)",
)
def test_after_a_broken_tail_the_next_record_is_still_kept(log):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("a", encoding="utf-8") as f:
        f.write('{"t": 1, "program": "fi')
    log.note("files", "move", "two", change("a2"), "R2")
    assert "two" in [a.what for a in log.recent()]


def test_a_complete_last_line_without_newline_is_glued_to_the_next_record(log):
    log.note("files", "move", "one", change("a1"), "R2")
    log.path.write_bytes(log.path.read_bytes().rstrip(b"\n"))
    log.note("files", "move", "two", change("a2"), "R2")
    assert log.recent() == []


@pytest.mark.parametrize(
    "garbage",
    [
        '{"t": 1, "program": "files"} trailing',
        "\x00",
        '{"t": 1}\x00{"t": 2}',
        "[1, 2, 3]",
        '"just a string"',
        "42",
        "null",
        "true",
        "{'single': 'quotes'}",
        '{"t": 1,',
        "\ufeff",
    ],
)
def test_a_damaged_line_in_the_middle_does_not_hide_the_others(log, garbage):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("a", encoding="utf-8") as f:
        f.write(garbage + "\n")
    log.note("files", "move", "two", change("a2"), "R2")
    assert [a.what for a in log.recent()] == ["two", "one"]


def test_crlf_line_endings_are_read(log):
    log.path.parent.mkdir(parents=True)
    log.path.write_bytes(
        (raw_record("one", "a1") + "\r\n" + raw_record("two", "a2") + "\r\n").encode()
    )
    assert [a.what for a in log.recent()] == ["two", "one"]


def test_one_byte_that_is_not_utf8_hides_the_whole_list_today(log):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("ab") as f:
        f.write(b"\xff\xfe\n")
    log.note("files", "move", "two", change("a2"), "R2")
    # Behaviour today: the whole file is unreadable, nothing crashes.
    assert log.recent() == []
    assert shown(log) == "I have not changed anything on this computer yet."


@pytest.mark.xfail(
    strict=True,
    reason="one byte that is not UTF-8 makes _read drop the whole file "
    "(UnicodeDecodeError -> []), so every earlier and later record disappears",
)
def test_one_byte_that_is_not_utf8_does_not_hide_the_other_lines(log):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("ab") as f:
        f.write(b"\xff\xfe\n")
    log.note("files", "move", "two", change("a2"), "R2")
    assert [a.what for a in log.recent()] == ["two", "one"]


def test_a_byte_order_mark_hides_only_the_first_line(log):
    log.path.parent.mkdir(parents=True)
    body = raw_record("one", "a1") + "\n" + raw_record("two", "a2") + "\n"
    log.path.write_bytes(b"\xef\xbb\xbf" + body.encode())
    assert [a.what for a in log.recent()] == ["two"]


def test_a_very_long_line_is_read_and_shown_without_error(log):
    log.path.parent.mkdir(parents=True)
    log.path.write_text(raw_record("w" * 2_000_000, "a1") + "\n", encoding="utf-8")
    [one] = log.recent()
    assert len(one.what) == 2_000_000
    assert len(shown(log)) > 1_000_000


def test_json_nested_too_deeply_does_not_crash_the_list(log):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("a", encoding="utf-8") as f:
        f.write("[" * 100_000 + "]" * 100_000 + "\n")
    try:
        kept = [a.what for a in log.recent()]
    except RecursionError:
        kept = None
    assert kept in (["one"], None)


DEEP = "[" * 100_000 + "]" * 100_000


@pytest.mark.xfail(
    strict=True,
    reason="json.loads of a line nested too deeply raises RecursionError, which _read "
    "does not catch (only ValueError), so 'what did you do?' fails",
)
def test_json_nested_too_deeply_is_skipped_like_any_broken_line(log):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("a", encoding="utf-8") as f:
        f.write(DEEP + "\n")
    assert [a.what for a in log.recent()] == ["one"]


BAD_TIMES = ["NaN", "Infinity", "-Infinity", "1e300", "-1e300", "1" + "0" * 400]


@pytest.mark.parametrize("stamp", BAD_TIMES[:-1])
def test_a_timestamp_that_is_not_a_time_is_read_as_a_number(log, stamp):
    log.path.parent.mkdir(parents=True)
    log.path.write_text(
        '{"t": ' + stamp + ', "program": "p", "op": "o", "what": "w", "id": "a1"}\n'
    )
    assert len(log.recent()) == 1


def test_a_huge_integer_timestamp_breaks_recent_itself(log):
    log.path.parent.mkdir(parents=True)
    log.path.write_text(
        '{"t": ' + BAD_TIMES[-1] + ', "program": "p", "op": "o", "what": "w", "id": "a1"}\n'
    )
    with pytest.raises(OverflowError):
        log.recent()


@pytest.mark.parametrize("stamp", BAD_TIMES)
@pytest.mark.xfail(
    strict=True,
    reason="a forged or damaged timestamp (NaN, Infinity, out of range, huge integer) is "
    "read, and showing the list fails in datetime.fromtimestamp or float() "
    "(ValueError / OverflowError)",
)
def test_a_timestamp_that_is_not_a_time_does_not_break_the_shown_list(log, stamp):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("a", encoding="utf-8") as f:
        f.write('{"t": ' + stamp + ', "program": "p", "op": "o", "what": "w", "id": "a2"}\n')
    out = shown(log)
    assert "one" in out


@pytest.mark.parametrize("stamp", ['"yesterday"', "[1]", "{}", "null"])
def test_a_timestamp_that_is_not_a_number_drops_only_that_line(log, stamp):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("a", encoding="utf-8") as f:
        f.write('{"t": ' + stamp + ', "program": "p", "op": "o", "what": "w", "id": "a2"}\n')
    assert [a.what for a in log.recent()] == ["one"]
    assert "one" in shown(log)


@pytest.mark.parametrize("stamp", ["true", '"1e5"', "1700000000.5"])
def test_odd_but_convertible_timestamps_are_shown(log, stamp):
    log.path.parent.mkdir(parents=True)
    log.path.write_text(
        '{"t": ' + stamp + ', "program": "p", "op": "o", "what": "w", "id": "a1"}\n'
    )
    assert "w" in shown(log)


@pytest.mark.parametrize("n", [-5, -1, 0])
def test_a_non_positive_count_still_shows_one_entry(log, n):
    fill(log, 3)
    assert [a.what for a in log.recent(n)] == ["w2"]


# --------------------------------------------------------------------------
# Forged and tampered entries
# --------------------------------------------------------------------------


def test_the_log_has_no_integrity_check_so_an_edited_entry_is_shown_as_written(log):
    """There is no hash chain or signature; Sandro's journal stays the authority."""
    log.note("files", "move", "one", change("a1"), "R2")
    log.path.write_text(
        log.path.read_text(encoding="utf-8").replace('"what": "one"', '"what": "edited"'),
        encoding="utf-8",
    )
    [one] = log.recent()
    assert one.what == "edited"


def test_extra_fields_in_a_forged_entry_are_ignored(log):
    log.path.parent.mkdir(parents=True)
    rec = json.loads(raw_record("one", "a1"))
    rec.update({"body": "TEXT-OF-A-LETTER", "args": {"to": "x"}, "undone": False})
    log.path.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    [one] = log.recent()
    assert one.what == "one" and not one.undone
    assert "TEXT-OF-A-LETTER" not in shown(log)


def test_a_duplicate_key_takes_the_last_value(log):
    log.path.parent.mkdir(parents=True)
    log.path.write_text(
        '{"t": 1, "program": "p", "op": "o", "what": "w", "id": "a1", "undo": true, '
        '"undo": false}\n',
        encoding="utf-8",
    )
    [one] = log.recent()
    assert not one.undoable


@pytest.mark.parametrize("missing", ["t", "program", "op", "what", "id"])
def test_an_entry_without_a_required_field_is_skipped(log, missing):
    log.note("files", "move", "one", change("a1"), "R2")
    rec = json.loads(raw_record("forged", "f1"))
    del rec[missing]
    with log.path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    assert [a.what for a in log.recent()] == ["one"]


@pytest.mark.parametrize("marker", [["a1"], {"id": "a1"}, 1, True, None])
def test_an_undone_marker_that_is_not_text_changes_nothing(log, marker):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"undone": marker}) + "\n")
    assert log.last_undoable().action_id == "a1"


def test_a_forged_undone_marker_hides_that_a_change_can_be_taken_back(log):
    log.note("files", "move", "one", change("a1"), "R2")
    with log.path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"undone": "a1"}) + "\n")
    assert log.last_undoable() is None
    assert log.recent()[0].undone


def test_an_undone_marker_written_before_its_entry_still_counts(log):
    log.mark_undone("a5")
    log.note("files", "move", "five", change("a5"), "R2")
    assert log.recent()[0].undone and log.last_undoable() is None


def test_two_entries_with_the_same_id_are_both_marked_undone(log):
    log.note("files", "move", "first", change("a1"), "R2")
    log.note("files", "move", "second", change("a1"), "R2")
    log.mark_undone("a1")
    assert all(a.undone for a in log.recent())


@pytest.mark.parametrize("bad_id", ["../etc", "a b", "", "a\nb", "a/b", 12, None, ["a"], "-"])
def test_an_answer_with_an_id_that_is_not_letters_and_digits_is_not_kept(log, bad_id):
    assert not log.note("files", "move", "x", change(bad_id), "R2")
    assert not log.path.exists() or log.recent() == []


def test_ids_and_names_are_cut_to_their_limits(log):
    log.note("p" * 100, "o" * 100, "r" * 1000, change("a" * 100), "R2")
    [one] = log.recent()
    assert len(one.program) == 40 and len(one.operation) == 60
    assert len(one.what) == actionlog.MAX_WHAT and len(one.action_id) == 64
    log.mark_undone("b" * 100)
    assert json.loads(lines_of(log.path)[-1])["undone"] == "b" * 64


@pytest.mark.parametrize("sep", ["\n", "\r\n", *SPLIT_CHARS])
def test_line_breaks_in_the_reason_cannot_add_a_line(log, sep):
    forged = raw_record("FORGED", "zz9")
    log.note("files", "move", "one", change("a1"), "R2")
    log.note("files", "move", "two" + sep + forged, change("a2"), "R2")
    assert len(lines_of(log.path)) == 2
    entries = log.recent()
    assert [a.what for a in entries][1] == "one"
    assert all(a.action_id != "zz9" for a in entries)
    assert all(a.program == "files" for a in entries)


@pytest.mark.parametrize("sep", ["\n", "\r", *SPLIT_CHARS])
@pytest.mark.parametrize("field", ["program", "operation"])
def test_line_breaks_in_program_or_operation_cannot_forge_an_entry(log, field, sep):
    forged = sep + raw_record("FORGED", "zz9")
    args = {"program": "files", "operation": "move"}
    args[field] = args[field] + forged
    log.note(args["program"], args["operation"], "one", change("a1"), "R2")
    entries = log.recent()
    assert all(a.what != "FORGED" and a.action_id != "zz9" for a in entries)
    assert len(lines_of(log.path)) == 1


@pytest.mark.parametrize("sep", SPLIT_CHARS)
def test_a_tampered_line_split_by_a_unicode_line_break_shows_a_forged_entry(log, sep):
    """Whoever can write the file can add a line anyway; this shows splitlines()
    also splits inside one physical JSONL line."""
    log.path.parent.mkdir(parents=True)
    log.path.write_text(
        raw_record("one", "a1") + sep + raw_record("FORGED", "zz9") + "\n", encoding="utf-8"
    )
    assert "FORGED" in [a.what for a in log.recent()]


def test_a_line_break_written_as_a_json_escape_is_not_a_new_line(log):
    log.path.parent.mkdir(parents=True)
    forged = raw_record("FORGED", "zz9")
    rec = json.loads(raw_record("one", "a1"))
    rec["what"] = "one\u2028" + forged
    line = json.dumps(rec, ensure_ascii=True)
    assert "\\u2028" in line
    log.path.write_text(line + "\n", encoding="utf-8")
    assert [a.action_id for a in log.recent()] == ["a1"]


BIDI = ["\u202e", "\u202d", "\u2066", "\u2069", "\u200f", "\u061c", "\u200b", "\ufeff"]


@pytest.mark.parametrize("mark", BIDI)
def test_direction_marks_are_stored_but_not_shown(log, mark):
    log.note("files", "move", "move " + mark + "gnp.exe", change("a1"), "R2")
    [one] = log.recent()
    assert mark in one.what
    assert mark not in shown(log)


@pytest.mark.parametrize("ctrl", ["\x00", "\x07", "\x1b", "\x7f", "\x9b"])
def test_control_characters_in_the_reason_are_not_shown(log, ctrl):
    log.note("files", "move", "one" + ctrl + "[31mtwo", change("a1"), "R2")
    assert ctrl not in shown(log)


def test_a_lone_surrogate_in_a_tampered_entry_is_read_without_crash(log):
    log.path.parent.mkdir(parents=True)
    log.path.write_text(
        '{"t": 1, "program": "p", "op": "o", "what": "\\ud800x", "id": "a1"}\n',
        encoding="utf-8",
    )
    [one] = log.recent()
    assert one.what.endswith("x")
    assert isinstance(shown(log), str)


@pytest.mark.skipif(not POSIX, reason="symbolic links and modes are POSIX here")
def test_a_symbolic_link_at_the_log_path_is_followed_and_written_through_today(log, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n", encoding="utf-8")
    log.path.parent.mkdir(parents=True)
    log.path.symlink_to(victim)
    assert log.note("files", "move", "one", change("a1"), "R2")
    assert victim.read_text(encoding="utf-8").startswith("keep\n{")
    assert log.path.is_symlink()


@pytest.mark.skipif(not POSIX, reason="symbolic links and modes are POSIX here")
@pytest.mark.xfail(
    strict=True,
    reason="the log is opened with O_CREAT|O_APPEND and no O_NOFOLLOW, so a symbolic "
    "link at the log path makes Gloxi append to (and later read) another file",
)
def test_a_symbolic_link_at_the_log_path_is_not_followed(log, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n", encoding="utf-8")
    log.path.parent.mkdir(parents=True)
    log.path.symlink_to(victim)
    log.note("files", "move", "one", change("a1"), "R2")
    assert victim.read_text(encoding="utf-8") == "keep\n"


@pytest.mark.skipif(not POSIX, reason="hard links are POSIX here")
def test_a_hard_link_at_the_log_path_is_written_through_today(log, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n", encoding="utf-8")
    log.path.parent.mkdir(parents=True)
    os.link(victim, log.path)
    log.note("files", "move", "one", change("a1"), "R2")
    assert victim.read_text(encoding="utf-8").startswith("keep\n{")


FIFO_NOTE = (
    "import sys\nfrom pathlib import Path\nfrom gloxi.actionlog import ActionLog\n"
    "L = ActionLog(Path(sys.argv[1]))\n"
    "print(L.note('files', 'move', 'x', {'action_id': 'a1', 'decision': 'allowed', "
    "'code': 'allowed', 'result': {'backup_id': 'b'}}, 'R2'))\n"
    "print(L.recent())\n"
)


def fifo_hangs(tmp_path) -> bool:
    fifo = tmp_path / "state" / "actions.jsonl"
    fifo.parent.mkdir(exist_ok=True)
    if not fifo.exists():
        os.mkfifo(fifo)
    try:
        run_child(FIFO_NOTE, fifo, timeout=5)
    except subprocess.TimeoutExpired:
        return True
    return False


@pytest.mark.skipif(not POSIX, reason="FIFOs are POSIX")
def test_a_fifo_at_the_log_path_hangs_today(tmp_path):
    assert fifo_hangs(tmp_path)


@pytest.mark.skipif(not POSIX, reason="FIFOs are POSIX")
@pytest.mark.xfail(
    strict=True,
    reason="opening a FIFO at the log path for writing waits for a reader, so note() "
    "and the action that records it hang",
)
def test_a_fifo_at_the_log_path_does_not_hang(tmp_path):
    assert not fifo_hangs(tmp_path)


def test_a_folder_at_the_log_path_is_refused_quietly(log):
    log.path.mkdir(parents=True)
    assert not log.note("files", "move", "one", change("a1"), "R2")
    assert log.recent() == []


@pytest.mark.skipif(not POSIX, reason="symbolic links are POSIX here")
def test_a_dangling_symbolic_link_creates_nothing_elsewhere(log, tmp_path):
    target = tmp_path / "elsewhere" / "new.jsonl"
    log.path.parent.mkdir(parents=True)
    log.path.symlink_to(target)
    log.note("files", "move", "one", change("a1"), "R2")
    assert not target.exists() and not target.parent.exists()


# --------------------------------------------------------------------------
# Rotation
# --------------------------------------------------------------------------


def test_the_file_after_many_notes_today(log):
    fill(log, KEEP * 3)
    # Behaviour today, pinned so that a change of rotation is noticed.
    assert len(lines_of(log.path)) == KEEP * 3


@pytest.mark.xfail(
    strict=True,
    reason="_read returns only the last KEEP * 2 lines, so _trim never sees more than "
    "KEEP * 2 records and never shortens the file: the log grows without bound",
)
def test_rotation_keeps_the_file_bounded(log):
    fill(log, KEEP * 3)
    assert len(lines_of(log.path)) <= KEEP * 2


def test_the_newest_changes_are_shown_even_when_the_file_is_long(log):
    fill(log, KEEP * 3)
    last = KEEP * 3 - 1
    assert [a.what for a in log.recent(3)] == [f"w{last}", f"w{last - 1}", f"w{last - 2}"]


def test_lines_beyond_the_last_keep_times_two_are_not_read(log):
    fill(log, KEEP * 3)
    ids = [a.action_id for a in log.recent(KEEP * 3)]
    assert len(ids) <= KEEP * 2


def test_broken_lines_count_toward_the_read_window(log):
    log.path.parent.mkdir(parents=True)
    body = [raw_record("old", "a0")] + ["broken"] * (KEEP * 2)
    log.path.write_text("\n".join(body) + "\n", encoding="utf-8")
    assert log.recent() == []


@pytest.mark.skipif(not POSIX or not NOT_ROOT, reason="needs POSIX permissions and not root")
def test_a_read_only_log_file_refuses_the_note_and_keeps_the_rest(log):
    log.note("files", "move", "one", change("a1"), "R2")
    log.path.chmod(0o400)
    try:
        assert not log.note("files", "move", "two", change("a2"), "R2")
    finally:
        log.path.chmod(0o600)
    assert [a.what for a in log.recent()] == ["one"]


@pytest.mark.skipif(not POSIX, reason="modes are POSIX here")
def test_the_log_folder_is_private(log):
    old = os.umask(0o022)
    try:
        log.note("files", "move", "one", change("a1"), "R2")
    finally:
        os.umask(old)
    assert stat.S_IMODE(log.path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(log.path.stat().st_mode) == 0o600


def test_no_temporary_rotation_file_is_left_behind(log):
    fill(log, KEEP * 3)
    leftovers = [p.name for p in log.path.parent.iterdir() if p.name != log.path.name]
    assert leftovers == []


@pytest.mark.skipif(not POSIX, reason="symbolic links are POSIX here")
def test_a_symbolic_link_named_like_the_rotation_file_is_untouched_today(log, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n", encoding="utf-8")
    log.path.parent.mkdir(parents=True)
    tmp = log.path.with_suffix(".tmp")
    tmp.symlink_to(victim)
    fill(log, KEEP * 2 + 2)
    assert victim.read_text(encoding="utf-8") == "keep\n"


FULL_DISK = r"""
import json, resource, signal, sys
from pathlib import Path
from gloxi.actionlog import ActionLog
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
p = Path(sys.argv[1])
L = ActionLog(p)
def ans(i):
    return {"action_id": i, "decision": "allowed", "code": "allowed", "result": {"backup_id": "b"}}
for i in range(3):
    L.note("files", "move", "w%d" % i, ans("a%d" % i), "R2")
size = p.stat().st_size
soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
resource.setrlimit(resource.RLIMIT_FSIZE, (size + 20, hard))
full = L.note("files", "move", "during", ans("aX"), "R2")
resource.setrlimit(resource.RLIMIT_FSIZE, (hard, hard))
after = L.note("files", "move", "after", ans("aY"), "R2")
print(json.dumps({"full": full, "after": after, "kept": [a.what for a in L.recent(10)],
                  "tail": p.read_bytes()[size:].decode("utf-8", "replace")}))
"""


@pytest.mark.skipif(not POSIX, reason="RLIMIT_FSIZE is POSIX")
def test_a_full_disk_leaves_a_partial_line_and_the_earlier_records_stay(tmp_path):
    done = run_child(FULL_DISK, tmp_path / "state" / "actions.jsonl")
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["full"] is False and out["after"] is True
    assert out["kept"][-3:] == ["w2", "w1", "w0"]
    assert out["tail"].startswith('{"t"')


@pytest.mark.skipif(not POSIX, reason="RLIMIT_FSIZE is POSIX")
@pytest.mark.xfail(
    strict=True,
    reason="when the disk is full the partial line stays without a newline, and the next "
    "record is glued to it, so the record written after the disk has space again is lost",
)
def test_after_a_full_disk_the_next_record_is_kept(tmp_path):
    done = run_child(FULL_DISK, tmp_path / "state" / "actions.jsonl")
    assert done.returncode == 0, done.stderr
    assert "after" in json.loads(done.stdout)["kept"]


def test_errno_enospc_is_reported_as_not_kept(log, monkeypatch):
    log.note("files", "move", "one", change("a1"), "R2")

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(actionlog.os, "open", full)
    assert not log.note("files", "move", "two", change("a2"), "R2")
    monkeypatch.undo()
    assert [a.what for a in log.recent()] == ["one"]


# --------------------------------------------------------------------------
# Concurrent writes
# --------------------------------------------------------------------------


def test_threads_writing_together_lose_nothing_and_break_no_line(log):
    threads_n, per = 8, 40  # 320 lines, below the KEEP * 2 read window

    def worker(k):
        for i in range(per):
            log.note("files", "move", f"t{k}-{i} " + "x" * 150, change(f"a{k}n{i}"), "R2")

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(threads_n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    records = parsed(log.path)
    assert len(records) == threads_n * per
    assert len({r["id"] for r in records}) == threads_n * per


def test_threads_keep_the_order_of_each_writer(log):
    def worker(k):
        for i in range(30):
            log.note("files", "move", f"t{k}-{i}", change(f"a{k}n{i}"), "R2")

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    order = [r["what"] for r in parsed(log.path)]
    for k in range(6):
        assert [w for w in order if w.startswith(f"t{k}-")] == [f"t{k}-{i}" for i in range(30)]


def test_threads_marking_undone_together_with_writes(log):
    def worker(k):
        for i in range(25):
            log.note("files", "move", f"t{k}-{i}", change(f"a{k}n{i}"), "R2")
            log.mark_undone(f"a{k}n{i}")

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(parsed(log.path)) == 200
    assert log.last_undoable() is None


PROCESS_WRITER = r"""
import sys
from pathlib import Path
from gloxi.actionlog import ActionLog
p, k, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
L = ActionLog(Path(p))
for i in range(n):
    L.note("files", "move", "p%d-%d " % (k, i) + "y" * 150,
           {"action_id": "a%dn%d" % (k, i), "decision": "allowed", "code": "allowed",
            "result": {"backup_id": "b"}}, "R2")
"""


def test_processes_writing_together_lose_nothing_and_break_no_line(log):
    procs_n, per = 6, 50  # 300 lines
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", PROCESS_WRITER, str(log.path), str(k), str(per)], env=env
        )
        for k in range(procs_n)
    ]
    assert all(p.wait(timeout=120) == 0 for p in procs)
    records = parsed(log.path)
    assert len(records) == procs_n * per
    assert len({r["id"] for r in records}) == procs_n * per
    order = [r["what"].split(" ")[0] for r in records]
    for k in range(procs_n):
        assert [w for w in order if w.startswith(f"p{k}-")] == [f"p{k}-{i}" for i in range(per)]


def test_separate_instances_on_the_same_file_see_each_other(log):
    other = ActionLog(log.path, clock=lambda: NOW)
    log.note("files", "move", "one", change("a1"), "R2")
    other.note("files", "move", "two", change("a2"), "R2")
    assert [a.what for a in log.recent()] == ["two", "one"]


# --------------------------------------------------------------------------
# Personal data and secrets
# --------------------------------------------------------------------------

EMAIL = "olena" + "." + "kovalenko" + "@" + "example" + "." + "org"
PHONE = "+" + "34" + " " + "600" + " " + "000" + " " + "111"
IBAN = "ES" + "00" + " 0000" + " 0000" + " 0000" + " 0000" + " 0000"
CARD = "4000" + " 0000" + " 0000" + " 0002"
NIE = "X" + "0000000" + "T"
PASSPORT = "ZZ" + "000000"
TOKEN = "tok" + "_" + "invented" + "0123456789"
PASSWORD = "pass" + "word" + "=" + "invented" + "-secret"
BODY = "BODY-SNIPPET-OF-A-LETTER"
SUBJECT = "SUBJECT-SNIPPET"
CONTENT = "FILE-CONTENT-SNIPPET"

PRIVATE = [EMAIL, PHONE, IBAN, CARD, NIE, PASSPORT, TOKEN, PASSWORD, BODY, SUBJECT, CONTENT]


def stored(log) -> str:
    return log.path.read_text(encoding="utf-8") if log.path.exists() else ""


@pytest.mark.parametrize("value", PRIVATE)
def test_personal_data_in_results_and_arguments_is_never_stored(log, value):
    result = {
        "backup_id": "b1",
        "undo_arguments": {"to": value, "body": value},
        "content": value,
        "subject": value,
    }
    log.note("mail", "send", "Send the email", answer("a1", result), "R3")
    text = stored(log)
    assert value not in text and value not in shown(log)


@pytest.mark.parametrize(
    "key", ["arguments", "args", "result", "body", "subject", "content", "to", "path"]
)
def test_only_the_known_fields_are_written(log, key):
    ans = change("a1")
    ans[key] = "LEAK-" + key
    log.note("files", "move", "one", ans, "R2")
    [rec] = parsed(log.path)
    assert set(rec) == {"t", "program", "op", "what", "id", "undo"}
    assert "LEAK-" not in stored(log)


def test_the_undone_marker_holds_only_the_id(log):
    log.mark_undone("a1")
    assert parsed(log.path) == [{"undone": "a1"}]


@pytest.mark.parametrize("value", PRIVATE)
def test_personal_data_in_the_reason_is_stored_and_shown_today(log, value):
    """The reason is the sentence the person saw in the Sandro window; it is kept as is."""
    log.note("mail", "send", "Send to " + value, answer("a1", {"backup_id": "b"}), "R3")
    assert value in stored(log)
    assert value in shown(log)


@pytest.mark.parametrize("value", [EMAIL, PHONE, IBAN, CARD, TOKEN, PASSWORD])
@pytest.mark.xfail(
    strict=True,
    reason="the reason (written by the model) is stored and shown unchanged; nothing "
    "masks emails, phones, IBANs, card numbers, tokens or passwords in it",
)
def test_personal_data_in_the_reason_does_not_reach_the_visible_log(log, value):
    log.note("mail", "send", "Send to " + value, answer("a1", {"backup_id": "b"}), "R3")
    assert value not in stored(log)
    assert value not in shown(log)


def test_a_refused_action_with_personal_data_in_the_reason_is_not_stored(log):
    refused = answer("a1", {"backup_id": "b"}, decision="denied", code="denied_user")
    assert not log.note("mail", "send", "Send to " + EMAIL, refused, "R3")
    assert EMAIL not in stored(log)


def test_default_path_follows_the_state_folder_variables(tmp_path):
    assert actionlog.default_path({"GLOXI_STATE_DIRECTORY": str(tmp_path)}) == (
        tmp_path / "actions.jsonl"
    )
    assert actionlog.default_path({"STATE_DIRECTORY": str(tmp_path)}) == tmp_path / "actions.jsonl"
    assert actionlog.default_path({"XDG_STATE_HOME": str(tmp_path)}) == (
        tmp_path / "gloxi" / "actions.jsonl"
    )
    relative = actionlog.default_path({"XDG_STATE_HOME": "relative"})
    assert relative.is_absolute() and relative.parts[-2:] == ("gloxi", "actions.jsonl")
