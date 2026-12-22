#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/bench_compare.py (D212). All cases and files are invented."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

import bench_compare as bc  # noqa: E402

TOOL = TOOLS / "bench_compare.py"
ON = {**os.environ, "VILNA_BENCH_COMPARE": "1"}
OFF = {k: v for k, v in os.environ.items() if k != "VILNA_BENCH_COMPARE"}


def row(case: str, passed: bool, lang: str = "uk", seconds: float | None = 1.0, **extra):
    data = {"set": "agent", "id": case, "lang": lang, "passed": passed, "failed_checks": []}
    if seconds is not None:
        data["seconds"] = seconds
    data.update(extra)
    return data


def doc(rows, **top):
    data = {
        "format": "gloxi-bench-results",
        "version": 1,
        "meta": {"model": "toy-model", "set": "agent", "date": "2026-01-01"},
        "summary": {"tasks": 999, "passed": 999},
        "results": rows,
    }
    data.update(top)
    return data


def write(tmp_path: Path, name: str, data) -> str:
    path = tmp_path / name
    if isinstance(data, (bytes, bytearray)):
        path.write_bytes(data)
    elif isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def run(argv, capsys, env_on=True):
    old = os.environ.get("VILNA_BENCH_COMPARE")
    if env_on:
        os.environ["VILNA_BENCH_COMPARE"] = "1"
    else:
        os.environ.pop("VILNA_BENCH_COMPARE", None)
    try:
        code = bc.main(argv)
    finally:
        if old is None:
            os.environ.pop("VILNA_BENCH_COMPARE", None)
        else:
            os.environ["VILNA_BENCH_COMPARE"] = old
    out = capsys.readouterr()
    return code, out.out, out.err


def pair(tmp_path, base_rows, cand_rows):
    return [
        "--base",
        write(tmp_path, "a.json", doc(base_rows)),
        "--candidate",
        write(tmp_path, "b.json", doc(cand_rows)),
    ]


# --- flag ---------------------------------------------------------------


def test_flag_off_exits_2(tmp_path, capsys):
    code, out, err = run(pair(tmp_path, [row("c1", True)], [row("c1", True)]), capsys, False)
    assert code == 2 and out == "" and "VILNA_BENCH_COMPARE=1" in err


def test_flag_other_value_is_off(tmp_path, capsys):
    os.environ["VILNA_BENCH_COMPARE"] = "yes"
    try:
        code = bc.main(pair(tmp_path, [row("c1", True)], [row("c1", True)]))
    finally:
        os.environ.pop("VILNA_BENCH_COMPARE", None)
    assert code == 2
    capsys.readouterr()


def test_help_works_with_flag_off(capsys):
    code, out, _err = run(["--help"], capsys, False)
    assert code == 0 and "--candidate" in out


def test_subprocess_flag_off_and_on(tmp_path):
    args = pair(tmp_path, [row("c1", True)], [row("c1", True)])
    off = subprocess.run(
        [sys.executable, str(TOOL), *args], env=OFF, capture_output=True, text=True, timeout=60
    )
    on = subprocess.run(
        [sys.executable, str(TOOL), *args], env=ON, capture_output=True, text=True, timeout=60
    )
    assert off.returncode == 2 and on.returncode == 0
    assert "no regression" in on.stdout


# --- classification -----------------------------------------------------


def test_all_statuses(tmp_path, capsys):
    base = [row("same", True), row("breaks", True), row("fixes", False), row("gone", True)]
    cand = [row("same", True), row("breaks", False), row("fixes", True), row("new", False)]
    code, out, _err = run([*pair(tmp_path, base, cand), "--json"], capsys)
    report = json.loads(out)
    status = {c["id"]: c["status"] for c in report["cases"]}
    assert status == {
        "same": "unchanged",
        "breaks": "broke",
        "fixes": "fixed",
        "gone": "removed",
        "new": "added",
    }
    assert report["counts"]["broke"] == 1 and code == 1


def test_summary_is_ignored(tmp_path, capsys):
    code, out, _e = run([*pair(tmp_path, [row("c", True)], [row("c", True)]), "--json"], capsys)
    assert json.loads(out)["pass_rate_pct"]["base"] == 100.0 and code == 0


def test_lang_and_set_split_cases(tmp_path, capsys):
    base = [row("c", True, "uk"), row("c", True, "en")]
    cand = [row("c", True, "uk"), row("c", False, "en")]
    code, out, _e = run([*pair(tmp_path, base, cand), "--json"], capsys)
    st = {(c["id"], c["lang"]): c["status"] for c in json.loads(out)["cases"]}
    assert st == {("c", "en"): "broke", ("c", "uk"): "unchanged"} and code == 1


def test_missing_set_uses_meta_set(tmp_path):
    data = doc([{"id": "c", "lang": "uk", "passed": True}])
    rows = bc.parse_document(data, "x")
    assert ("agent", "c", "uk") in rows


def test_missing_lang_defaults(tmp_path):
    rows = bc.parse_document(doc([{"set": "s", "id": "c", "passed": True}]), "x")
    assert ("s", "c", "-") in rows


def test_no_meta_set_defaults_to_dash():
    data = doc([{"id": "c", "passed": True}], meta={})
    assert ("-", "c", "-") in bc.parse_document(data, "x")


@pytest.mark.parametrize(
    ("b", "c", "expected"),
    [
        ((3, 3), (0, 3), "broke"),
        ((2, 3), (1, 3), "broke"),
        ((1, 3), (2, 3), "fixed"),
        ((2, 4), (3, 4), "fixed"),
        ((2, 4), (2, 4), "flaky"),
        ((3, 3), (2, 3), "flaky"),
        ((0, 2), (0, 2), "unchanged"),
        ((2, 2), (2, 2), "unchanged"),
    ],
)
def test_classify_majority(b, c, expected):
    def sp(p, n):
        return bc.Spread(runs=n, passes=p)

    assert bc.classify(sp(*b), sp(*c)) == expected


def test_classify_missing_sides():
    assert bc.classify(None, bc.Spread(1, 1)) == "added"
    assert bc.classify(bc.Spread(1, 1), None) == "removed"


# --- spread between repeats --------------------------------------------


def test_spread_across_repeats(tmp_path, capsys):
    b = [
        write(tmp_path, f"b{i}.json", doc([row("c", True, seconds=s)]))
        for i, s in enumerate((1.0, 2.0, 3.0))
    ]
    c = [
        write(tmp_path, f"c{i}.json", doc([row("c", p, seconds=4.0)]))
        for i, p in enumerate((True, False, True, False))
    ]
    argv = [x for p in b for x in ("--base", p)] + [x for p in c for x in ("--candidate", p)]
    code, out, _e = run([*argv, "--json", "--max-drop-pct", "100"], capsys)
    case = json.loads(out)["cases"][0]
    assert case["base"] == {
        "runs": 3,
        "passes": 3,
        "pass_rate": 1.0,
        "stdev": 0.0,
        "flaky": False,
        "seconds_min": 1.0,
        "seconds_max": 3.0,
        "seconds_median": 2.0,
    }
    assert case["candidate"]["stdev"] == 0.5 and case["candidate"]["flaky"] is True
    assert case["status"] == "broke" and code == 1
    assert json.loads(out)["runs"] == {"base": 3, "candidate": 4}


def test_spread_single_run_and_no_seconds():
    sp = bc.Spread(runs=1, passes=1)
    d = sp.as_dict()
    assert d["stdev"] == 0.0 and d["seconds_min"] is None and d["seconds_median"] is None
    assert bc.Spread().rate == 0.0


def test_stdev_value():
    assert bc.Spread(runs=4, passes=1).stdev == pytest.approx(0.4330, abs=1e-4)


# --- thresholds ---------------------------------------------------------


def many(n_pass, n_total, prefix="c"):
    return [row(f"{prefix}{i}", i < n_pass) for i in range(n_total)]


def test_max_regressions_boundary(tmp_path, capsys):
    base = many(20, 20)
    cand = many(18, 20)
    args = [*pair(tmp_path, base, cand), "--max-drop-pct", "100"]
    assert run([*args, "--max-regressions", "2"], capsys)[0] == 0
    assert run([*args, "--max-regressions", "1"], capsys)[0] == 1


def test_drop_pct_boundary(tmp_path, capsys):
    base = many(20, 20)
    cand = many(19, 20)  # 5.0 points
    args = [*pair(tmp_path, base, cand), "--max-regressions", "5"]
    assert run([*args, "--max-drop-pct", "5"], capsys)[0] == 0
    assert run([*args, "--max-drop-pct", "4.99"], capsys)[0] == 1


def test_defaults_zero_regressions(tmp_path, capsys):
    code, out, _e = run(pair(tmp_path, many(40, 40), many(39, 40)), capsys)
    assert code == 1 and "regression over the limit" in out


def test_improvement_never_fails(tmp_path, capsys):
    code, _o, _e = run(pair(tmp_path, many(0, 10), many(10, 10)), capsys)
    assert code == 0


def test_removed_cases_do_not_fail(tmp_path, capsys):
    code, out, _e = run(
        [*pair(tmp_path, [row("a", True), row("b", False)], [row("a", True)]), "--json"], capsys
    )
    r = json.loads(out)
    assert code == 0 and r["common_cases"] == 1 and r["counts"]["removed"] == 1


def test_no_common_cases(tmp_path, capsys):
    code, out, _e = run([*pair(tmp_path, [row("a", True)], [row("b", True)]), "--json"], capsys)
    r = json.loads(out)
    assert code == 0 and r["pass_rate_pct"] == {"base": 0.0, "candidate": 0.0, "drop": 0.0}


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("--max-regressions", "-1"),
        ("--max-regressions", "1.5"),
        ("--max-regressions", "x"),
        ("--max-drop-pct", "nan"),
        ("--max-drop-pct", "inf"),
        ("--max-drop-pct", "-0.1"),
        ("--max-drop-pct", "abc"),
    ],
)
def test_bad_thresholds(tmp_path, capsys, flag, value):
    code, _o, err = run([*pair(tmp_path, [row("a", True)], [row("a", True)]), flag, value], capsys)
    assert code == 2 and flag in err


def test_usage_errors(tmp_path, capsys):
    assert run(["--base", "x"], capsys)[0] == 2
    assert run([], capsys)[0] == 2
    assert run(["--bogus"], capsys)[0] == 2


# --- output -------------------------------------------------------------


def test_markdown_sections(tmp_path, capsys):
    base = [row("x", True), row("y", False), row("z", True, seconds=None)]
    cand = [row("x", False), row("y", True)]
    code, out, _e = run(pair(tmp_path, base, cand), capsys)
    for head in (
        "# Bench comparison",
        "## Broke",
        "## Fixed",
        "## Added",
        "## Removed",
        "## Flaky",
    ):
        assert head in out
    assert "- agent/x/uk: 1/1 1.0-1.0s -> 0/1 1.0-1.0s" in out
    assert "- agent/z/uk: 1/1 -> -" in out
    assert "none" in out and code == 1
    assert "(-0.0 points)" not in out


def test_markdown_shows_sd_only_for_repeats():
    case = {"runs": 2, "passes": 1, "stdev": 0.5, "seconds_min": None, "seconds_max": None}
    assert bc._spread_text(case) == "1/2 sd 0.5"
    assert bc._spread_text(None) == "-"


def test_markdown_truncates(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(bc, "MAX_SHOWN", 3)
    code, out, _e = run(pair(tmp_path, many(10, 10), many(0, 10)), capsys)
    assert "... and 7 more." in out and out.count("\n- agent/") == 3 and code == 1


def test_json_is_ascii_and_sorted(tmp_path, capsys):
    _c, out, _e = run([*pair(tmp_path, [row("ключ", True)], [row("ключ", True)]), "--json"], capsys)
    assert out.isascii() and json.loads(out)["cases"][0]["id"] == "ключ"
    assert json.loads(out)["format"] == "vilna-bench-compare"


def test_deterministic(tmp_path, capsys):
    args = [*pair(tmp_path, many(3, 9), many(5, 9)), "--json"]
    assert run(args, capsys)[1] == run(args, capsys)[1]


# --- hostile corpus -----------------------------------------------------


@pytest.mark.parametrize(
    ("content", "needle"),
    [
        (b"", "not valid JSON"),
        (b"{", "not valid JSON"),
        (b"\xff\xfe{}", "not valid UTF-8"),
        (b'{"a":1}\x00', "NUL"),
        (b'{"format":"gloxi-bench-results","format":"x"}', "repeats a key"),
        (
            b'{"format":"gloxi-bench-results","version":1,"meta":{},"results":[{"id":"a","passed":true,"seconds":NaN}]}',
            "NaN",
        ),
        (b'{"x": Infinity}', "NaN"),
        (b'{"x": -Infinity}', "NaN"),
        (b"[]", "not a gloxi-bench-results"),
        (b'{"format":"other"}', "not a gloxi-bench-results"),
        (b'{"format":"gloxi-bench-results","version":2,"results":[]}', "version"),
        (b'{"format":"gloxi-bench-results","version":0,"results":[]}', "version"),
        (b'{"format":"gloxi-bench-results","version":true,"results":[]}', "version"),
        (b'{"format":"gloxi-bench-results","version":"1","results":[]}', "version"),
        (b'{"format":"gloxi-bench-results","version":1,"results":{}}', "no results"),
        (b'{"format":"gloxi-bench-results","version":1}', "no results"),
        (b"[" * 70 + b"]" * 70, "nested deeper"),
        (b'{"a":' * 70 + b"1" + b"}" * 70, "nested deeper"),
    ],
)
def test_hostile_files(tmp_path, capsys, content, needle):
    bad = write(tmp_path, "bad.json", content)
    good = write(tmp_path, "good.json", doc([row("a", True)]))
    code, out, err = run(["--base", good, "--candidate", bad], capsys)
    assert code == 2 and out == "" and needle in err


def test_brackets_inside_strings_do_not_count_as_depth(tmp_path, capsys):
    good = write(tmp_path, "g.json", doc([row("[" * 250 + '\\"{', True)]))
    code, _o, _e = run(["--base", good, "--candidate", good], capsys)
    assert code == 2  # id too long, but not a depth error
    good2 = write(tmp_path, "g2.json", doc([row("[{" * 40 + '\\"', True)]))
    assert run(["--base", good2, "--candidate", good2], capsys)[0] == 0


def test_depth_check_exact_limit():
    assert bc._depth_ok("[" * 64 + "]" * 64, 64)
    assert not bc._depth_ok("[" * 65 + "]" * 65, 64)
    assert bc._depth_ok('"\\\\"' + "[]", 1)


@pytest.mark.parametrize(
    ("bad_row", "needle"),
    [
        ("nope", "not an object"),
        ({"set": "s", "lang": "uk", "passed": True}, "id must be"),
        ({"id": "", "passed": True}, "id must be"),
        ({"id": "   ", "passed": True}, "id must be"),
        ({"id": 5, "passed": True}, "id must be"),
        ({"id": "a", "set": 3, "passed": True}, "set must be"),
        ({"id": "a", "lang": None, "passed": True}, "lang must be"),
        ({"id": "a"}, "passed must be"),
        ({"id": "a", "passed": 1}, "passed must be"),
        ({"id": "a", "passed": "true"}, "passed must be"),
        ({"id": "a", "passed": True, "seconds": -1}, "seconds must be"),
        ({"id": "a", "passed": True, "seconds": "1"}, "seconds must be"),
        ({"id": "a", "passed": True, "seconds": True}, "seconds must be"),
        ({"id": "a" * 201, "passed": True}, "longer than"),
    ],
)
def test_bad_rows(tmp_path, capsys, bad_row, needle):
    bad = write(tmp_path, "bad.json", doc([row("ok", True), bad_row]))
    code, _o, err = run(["--base", bad, "--candidate", bad], capsys)
    assert code == 2 and needle in err and "result 1" in err


def test_id_of_exactly_200_is_fine():
    assert bc.parse_document(doc([row("a" * 200, True)]), "x")


def test_seconds_zero_and_int_ok():
    rows = bc.parse_document(doc([row("a", True, seconds=0), row("b", True, seconds=3)]), "x")
    assert rows[("agent", "a", "uk")].seconds == 0.0
    assert isinstance(rows[("agent", "b", "uk")].seconds, float)


def test_duplicate_case_in_one_file(tmp_path, capsys):
    bad = write(tmp_path, "d.json", doc([row("twin", True), row("twin", False)]))
    code, _o, err = run(["--base", bad, "--candidate", bad], capsys)
    assert code == 2 and "appears twice" in err and "agent/twin/uk" in err


def test_same_id_other_lang_is_not_duplicate():
    assert len(bc.parse_document(doc([row("t", True, "uk"), row("t", True, "en")]), "x")) == 2


@pytest.mark.parametrize(
    "evil",
    [
        "a\u202ecba",
        "a\u2066b\u2069",
        "a\u200bb",
        "line\nbreak",
        "tab\tx",
        "esc\x1b[31m",
        "bell\x07",
        "a\u2028b",
        "x\U000e0041y",
    ],
)
def test_control_and_bidi_ids_are_escaped(tmp_path, capsys, evil):
    code, out, _e = run(pair(tmp_path, [row(evil, True)], [row(evil, False)]), capsys)
    assert code == 1
    line = next(x for x in out.splitlines() if x.startswith("- agent/"))
    assert line.isprintable() and "\\u" in line or "\\U" in line


def test_safe_text_keeps_plain_and_cuts():
    assert bc.safe_text("Привіт світ") == "Привіт світ"
    assert bc.safe_text("abcdef", 3) == "abc..."
    assert bc.safe_text("\U000e0041") == "\\U000e0041"
    assert bc.safe_text("\u202e") == "\\u202e"


def test_evil_path_is_escaped(tmp_path, capsys):
    good = write(tmp_path, "g.json", doc([row("a", True)]))
    code, _o, err = run(["--base", good, "--candidate", str(tmp_path / "no\u202efile")], capsys)
    assert code == 2 and "\\u202e" in err and "no such file" in err


def test_folder_and_symlink_rejected(tmp_path, capsys):
    good = write(tmp_path, "g.json", doc([row("a", True)]))
    link = tmp_path / "link.json"
    link.symlink_to(good)
    assert run(["--base", good, "--candidate", str(tmp_path)], capsys)[0] == 2
    code, _o, err = run(["--base", good, "--candidate", str(link)], capsys)
    assert code == 2 and "not a regular file" in err


def test_unreadable_file(tmp_path, capsys, monkeypatch):
    good = write(tmp_path, "g.json", doc([row("a", True)]))

    def boom(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(bc.os, "open", boom)
    code, _o, err = run(["--base", good, "--candidate", good], capsys)
    assert code == 2 and "cannot read" in err


def test_lstat_error(tmp_path, capsys, monkeypatch):
    def boom(_p):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(bc.os, "lstat", boom)
    code, _o, err = run(["--base", "a", "--candidate", "b"], capsys)
    assert code == 2 and "cannot read" in err


def test_too_big_file(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(bc, "MAX_BYTES", 100)
    big = write(tmp_path, "big.json", doc([row(f"c{i}", True) for i in range(20)]))
    code, _o, err = run(["--base", big, "--candidate", big], capsys)
    assert code == 2 and "larger than the limit of 100" in err


def test_file_growing_after_stat(tmp_path, monkeypatch):
    path = write(tmp_path, "g.json", "x" * 50)
    monkeypatch.setattr(bc, "MAX_BYTES", 60)
    real = bc.os.lstat

    class Fake:
        st_mode = real(path).st_mode
        st_size = 10

    monkeypatch.setattr(bc.os, "lstat", lambda _p: Fake)
    Path(path).write_text("x" * 100)
    with pytest.raises(bc.InputError, match="larger than"):
        bc.read_json(path)


def test_too_many_results(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(bc, "MAX_RESULTS", 5)
    f = write(tmp_path, "m.json", doc(many(6, 6)))
    code, _o, err = run(["--base", f, "--candidate", f], capsys)
    assert code == 2 and "more than 5 results" in err
    ok = write(tmp_path, "ok.json", doc(many(5, 5)))
    assert run(["--base", ok, "--candidate", ok], capsys)[0] == 0


def test_too_many_files(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(bc, "MAX_FILES", 2)
    f = write(tmp_path, "f.json", doc([row("a", True)]))
    args = ["--base", f, "--base", f, "--base", f, "--candidate", f]
    code, _o, err = run(args, capsys)
    assert code == 2 and "More than 2 files" in err
    assert run(["--base", f, "--base", f, "--candidate", f, "--candidate", f], capsys)[0] == 0


def test_huge_real_input_is_fast(tmp_path, capsys):
    rows = [row(f"case-{i}", i % 3 != 0, seconds=i % 7) for i in range(20_000)]
    rows2 = [row(f"case-{i}", i % 3 != 1, seconds=i % 5) for i in range(20_000)]
    code, out, _e = run([*pair(tmp_path, rows, rows2), "--json"], capsys)
    r = json.loads(out)
    assert code == 1 and len(r["cases"]) == 20_000


def test_long_string_value_inside_limit(tmp_path, capsys):
    f = write(tmp_path, "l.json", doc([row("a", True, answer="z" * 200_000)]))
    assert run(["--base", f, "--candidate", f], capsys)[0] == 0


def test_messages_use_gettext_keys():
    t = bc.Translator()
    assert t("missing", path="p") == "p: no such file."
    assert t("missing") == "{path}: no such file."
    assert all(v.isascii() for v in bc.M.values())


# --- exact limits and rounding (mutation guards) ------------------------


def test_documented_limits():
    assert (bc.MAX_BYTES, bc.MAX_DEPTH, bc.MAX_RESULTS) == (50 * 1024 * 1024, 64, 200_000)
    assert (bc.MAX_FILES, bc.MAX_ID_CHARS, bc.MAX_SHOWN) == (64, 200, 200)
    assert (bc.DEFAULT_MAX_REGRESSIONS, bc.DEFAULT_MAX_DROP_PCT, bc.VERSION) == (0, 5.0, 1)


def test_safe_text_boundaries():
    assert bc.safe_text("abc", 3) == "abc"
    assert bc.safe_text("\uffff") == "\\uffff"


def test_depth_escapes_and_closing():
    assert bc._depth_ok('"x\\"[[["', 0)
    assert not bc._depth_ok('"x\\\\"[', 0)
    assert bc._depth_ok("[][][]", 1)


def test_file_exactly_at_limit(tmp_path, monkeypatch):
    text = json.dumps(doc([row("a", True)]))
    path = write(tmp_path, "e.json", text)
    monkeypatch.setattr(bc, "MAX_BYTES", len(text.encode()))
    assert bc.read_json(path)["format"] == "gloxi-bench-results"


def test_two_runs_spread():
    assert bc.Spread(runs=2, passes=1).stdev == 0.5
    assert bc.Spread(runs=2, passes=1).flaky
    assert not bc.Spread(runs=2, passes=0).flaky
    assert not bc.Spread(runs=2, passes=2).flaky


def test_rounding(tmp_path, capsys):
    b = [write(tmp_path, f"b{i}.json", doc([row("c", i == 0, seconds=1.23456)])) for i in range(3)]
    c = write(tmp_path, "c.json", doc([row("c", False, seconds=2.34567)]))
    argv = [x for p in b for x in ("--base", p)] + ["--candidate", c, "--json"]
    code, out, _e = run(argv, capsys)
    r = json.loads(out)
    case = r["cases"][0]["base"]
    assert case["pass_rate"] == 0.3333 and case["stdev"] == 0.4714
    assert case["seconds_min"] == case["seconds_max"] == case["seconds_median"] == 1.235
    assert r["pass_rate_pct"] == {"base": 33.33, "candidate": 0.0, "drop": 33.33}
    assert r["version"] == 1 and code == 1
    assert out.startswith('{\n  "cases"')


def test_markdown_delta_sign(tmp_path, capsys):
    _c, out, _e = run(pair(tmp_path, many(20, 20), many(19, 20)), capsys)
    assert "(-5.0 points)" in out
    _c, out, _e = run(pair(tmp_path, many(19, 20), many(20, 20)), capsys)
    assert "(5.0 points)" in out


def test_markdown_exactly_max_shown(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(bc, "MAX_SHOWN", 3)
    _c, out, _e = run(pair(tmp_path, many(3, 3), many(0, 3)), capsys)
    assert "more." not in out


def test_base_is_required(tmp_path, capsys):
    f = write(tmp_path, "f.json", doc([row("a", True)]))
    assert run(["--candidate", f], capsys)[0] == 2


def test_depth_after_closing_still_counts():
    assert not bc._depth_ok("[][[]]", 1)
    assert bc._depth_ok("[][[]]", 2)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
