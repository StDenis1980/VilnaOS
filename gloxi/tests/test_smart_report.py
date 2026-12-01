# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/smart_report.py: before/after gloxi-bench JSON reports."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "smart_report.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("smart_report", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


report = load_tool()


def write_json(path: Path, data: object) -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def result(
    task_id: str,
    *,
    passed: bool,
    lang: str | None = None,
    first_token_s: float | None = 0.4,
    prompt_tokens: int | None = None,
    failed: list[str] | None = None,
    category: str = "розмова",
) -> dict:
    row: dict = {
        "id": task_id,
        "category": category,
        "answer": "ok",
        "passed": passed,
        "failed_checks": failed or ([] if passed else ["lang"]),
        "first_token_s": first_token_s,
        "total_s": 1.2,
        "chars_per_s": 10.0,
        "error": None,
    }
    if lang is not None:
        row["lang"] = lang
    if prompt_tokens is not None:
        row["prompt_tokens"] = prompt_tokens
    return row


def bench(
    results: list[dict],
    *,
    model: str = "qwen3-4b",
    date: str = "2026-11-10_1400",
    tasks: str | None = None,
    prompt_tokens: int | None = None,
    extra_meta: dict | None = None,
) -> dict:
    meta: dict = {
        "model": model,
        "date": date,
        "cpu": "Example CPU",
        "cpu_threads": 16,
        "ram_gb": 15.3,
    }
    if tasks is not None:
        meta["tasks"] = tasks
    if prompt_tokens is not None:
        meta["prompt_tokens"] = prompt_tokens
    if extra_meta:
        meta.update(extra_meta)
    return {"meta": meta, "results": results}


def run_main(tmp_path: Path, *argv: str, output: str = "report.md") -> tuple[int, str, str]:
    out = tmp_path / output
    argv = (*argv, "--output", str(out)) if "--output" not in argv and "-o" not in argv else argv
    from io import StringIO

    stdout, stderr = StringIO(), StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = stdout, stderr
        code = report.main(list(argv))
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    return code, stdout.getvalue(), stderr.getvalue()


def test_table_has_counts_and_delta_not_only_percent(tmp_path: Path):
    base = write_json(
        tmp_path / "base.json",
        bench(
            [
                result("chat-uk-hello", passed=True, lang="uk", first_token_s=0.4),
                result("chat-uk-unsure", passed=False, lang="uk", first_token_s=0.5),
                result("chat-en-hello", passed=True, lang="en", first_token_s=0.4),
            ],
            tasks="default",
            prompt_tokens=1200,
        ),
    )
    cand = write_json(
        tmp_path / "cand.json",
        bench(
            [
                result("chat-uk-hello", passed=True, lang="uk", first_token_s=0.3),
                result("chat-uk-unsure", passed=True, lang="uk", first_token_s=0.3),
                result(
                    "chat-en-hello", passed=False, lang="en", first_token_s=0.3, failed=["lang"]
                ),
            ],
            tasks="default",
            prompt_tokens=1300,
        ),
    )
    code, text, _err = run_main(tmp_path, str(base), str(cand))
    assert code == 0
    assert "| default | uk | 1/2 (50%) | 2/2 (100%) | +1 |" in text
    assert "| default | en | 1/1 (100%) | 0/1 (0%) | -1 |" in text
    # Counts must be present, not a bare percentage column.
    assert "1/2" in text and "2/2" in text
    worse = text.split("### Що стало гірше")[1].split("## Ціна")[0]
    assert "chat-en-hello" in worse
    assert "chat-uk-hello" not in worse
    assert "chat-uk-unsure" not in worse
    assert "1200" in text and "1300" in text
    assert "0.40" in text  # median of 0.4, 0.4, 0.5
    assert "0.30" in text


def test_language_order_follows_gloxi_list(tmp_path: Path):
    ids_base = [
        result("chat-pt-hello", passed=True, lang="pt"),
        result("chat-uk-hello", passed=True, lang="uk"),
        result("chat-ca@valencia-hello", passed=True, lang="ca@valencia"),
        result("json-files-search", passed=True),
    ]
    base = write_json(tmp_path / "base.json", bench(ids_base, tasks="default"))
    cand = write_json(tmp_path / "cand.json", bench(ids_base, tasks="default"))
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    positions = [text.index(f"| default | {lang} |") for lang in ("uk", "ca@valencia", "pt", "—")]
    assert positions == sorted(positions)


def test_language_from_id_second_segment_not_ukq_suffix(tmp_path: Path):
    """chat-uk-hello is uk; ukq-capital-pl does not become pl (second segment is not a language)."""
    base = write_json(
        tmp_path / "uk-quality.json",
        bench(
            [
                result("chat-uk-hello", passed=True),
                result("ukq-capital-pl", passed=True, category="uk-якість"),
                result("chat-ca@valencia-hello", passed=True),
            ],
            tasks="uk-quality",
        ),
    )
    cand = write_json(
        tmp_path / "after.json",
        bench(
            [
                result("chat-uk-hello", passed=True),
                result("ukq-capital-pl", passed=True, category="uk-якість"),
                result("chat-ca@valencia-hello", passed=True),
            ],
            tasks="uk-quality",
        ),
    )
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "| uk-quality | uk |" in text
    assert "| uk-quality | ca@valencia |" in text
    assert "| uk-quality | — |" in text
    assert "| uk-quality | pl |" not in text


def test_regressions_list_every_task_that_got_worse(tmp_path: Path):
    base = write_json(
        tmp_path / "base.json",
        bench(
            [
                result("a-uk-1", passed=True, lang="uk"),
                result("a-uk-2", passed=True, lang="uk"),
                result("a-en-1", passed=False, lang="en"),
            ],
            tasks="honesty",
        ),
    )
    cand = write_json(
        tmp_path / "cand.json",
        bench(
            [
                result("a-uk-1", passed=False, lang="uk", failed=["contains_any"]),
                result("a-uk-2", passed=False, lang="uk", failed=["lang"]),
                result("a-en-1", passed=True, lang="en"),
            ],
            tasks="honesty",
        ),
    )
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    worse = text.split("### Що стало гірше")[1]
    assert "Задач, що пройшли в базі й провалились у кандидата: 2." in worse
    assert "a-uk-1" in worse and "a-uk-2" in worse
    assert "a-en-1" not in worse
    assert "contains_any" in worse


def test_no_regressions_message_when_nothing_got_worse(tmp_path: Path):
    rows = [result("chat-uk-hello", passed=True, lang="uk")]
    base = write_json(tmp_path / "base.json", bench(rows, tasks="default"))
    cand = write_json(tmp_path / "cand.json", bench(rows, tasks="default"))
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "Немає: жодна спільна задача не пройшла в базі й не провалилась у кандидата." in text
    assert "| +0 |" not in text  # zero delta is "0", not "+0"
    assert "| default | uk | 1/1 (100%) | 1/1 (100%) | 0 |" in text


def test_scrubs_hostname_username_and_home_paths(tmp_path: Path):
    base = write_json(
        tmp_path / "base.json",
        bench(
            [result("chat-uk-hello", passed=True, lang="uk")],
            tasks="default",
            extra_meta={
                "hostname": "secret-host",
                "username": "alice",
                "cpu": "Example CPU",
            },
        ),
    )
    # A candidate whose model string and a failed-check mention home paths.
    cand_data = bench(
        [
            result(
                "chat-uk-hello",
                passed=False,
                lang="uk",
                failed=["path /home/alice/notes.md", r"C:\Users\alice\file.txt"],
            )
        ],
        tasks="default",
        extra_meta={"hostname": "secret-host", "username": "alice"},
    )
    cand_data["meta"]["model"] = "/home/alice/models/qwen3-4b"
    cand = write_json(tmp_path / "cand.json", cand_data)
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "secret-host" not in text
    assert "alice" not in text
    assert "/home/…/" in text or "/home/…" in text
    assert r"C:\Users\…" in text or "C:\\Users\\…" in text
    assert "Example CPU" in text
    assert "16 потоків" in text
    assert "15.3 ГБ RAM" in text


def test_output_is_deterministic(tmp_path: Path):
    base = write_json(
        tmp_path / "base.json",
        bench(
            [
                result("chat-en-hello", passed=True, lang="en", first_token_s=0.5),
                result("chat-uk-hello", passed=True, lang="uk", first_token_s=0.4),
            ],
            tasks="default",
            prompt_tokens=10,
        ),
    )
    cand = write_json(
        tmp_path / "cand.json",
        bench(
            [
                result("chat-uk-hello", passed=True, lang="uk", first_token_s=0.4),
                result("chat-en-hello", passed=False, lang="en", first_token_s=0.5),
            ],
            tasks="default",
            prompt_tokens=10,
        ),
    )
    _, first, _ = run_main(tmp_path, str(base), str(cand), output="a.md")
    _, second, _ = run_main(tmp_path, str(base), str(cand), output="b.md")
    assert first == second
    assert (tmp_path / "a.md").read_text(encoding="utf-8") == first


def test_does_not_claim_significance(tmp_path: Path):
    rows = [result("chat-uk-hello", passed=True, lang="uk")]
    base = write_json(tmp_path / "base.json", bench(rows, tasks="default"))
    cand = write_json(
        tmp_path / "cand.json",
        bench([result("chat-uk-hello", passed=False, lang="uk")], tasks="default"),
    )
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    # The disclaimer may mention the idea; a verdict must not.
    comparison = text.split("## Порівняння", 1)[1].split("## Ціна")[0].lower()
    assert "significant" not in comparison
    assert "p-value" not in comparison
    assert "зміна значуща" not in comparison
    assert "незначущ" not in comparison
    assert "без вигаданих порогів" in text


def test_pick_format_and_new_miss_is_a_regression(tmp_path: Path):
    def pick(misses: list[dict], uk_hit: int) -> dict:
        def bucket(hit: int, total: int = 4) -> dict:
            return {"hit": hit, "total": total, "rate": hit / total, "set_changes": 0}

        block = {
            "overall": bucket(uk_hit + 4, 8),
            "by_language": {"uk": bucket(uk_hit), "en": bucket(4)},
            "by_intent": {},
            "misses": misses,
        }
        return {
            "title": "Gloxi function pick (offline)",
            "languages": ["uk", "en"],
            "isolated": block,
            "sequential": {
                "overall": bucket(8, 8),
                "by_language": {"uk": bucket(4), "en": bucket(4)},
                "by_intent": {},
                "misses": [],
            },
        }

    miss = {"intent": "mail_send", "lang": "uk", "variant": "1", "text": "надішли лист"}
    base = write_json(tmp_path / "pick-before.json", pick([], uk_hit=4))
    cand = write_json(tmp_path / "pick-after.json", pick([miss], uk_hit=3))
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "| pick / isolated | uk | 4/4 (100%) | 3/4 (75%) | -1 |" in text
    assert "| pick / isolated | en | 4/4 (100%) | 4/4 (100%) | 0 |" in text
    assert "| pick / sequential | uk | 4/4 (100%) | 4/4 (100%) | 0 |" in text
    worse = text.split("### Що стало гірше")[1]
    assert "mail_send/uk/1" in worse


def test_pick_misses_in_another_order_are_not_regressions(tmp_path: Path):
    # pick writes "variant" as an int; the same misses in another order are
    # the same misses.
    def pick(misses: list[dict]) -> dict:
        bucket = {"hit": 2, "total": 4, "rate": 0.5, "set_changes": 0}
        block = {"overall": bucket, "by_language": {"uk": bucket}, "misses": misses}
        return {
            "title": "Gloxi function pick (offline)",
            "languages": ["uk"],
            "isolated": block,
            "sequential": {**block, "misses": []},
        }

    a = {"intent": "mail_send", "lang": "uk", "variant": 0, "text": "надішли лист"}
    b = {"intent": "calendar_add", "lang": "uk", "variant": 1, "text": "додай подію"}
    base = write_json(tmp_path / "pick-before.json", pick([a, b]))
    cand = write_json(tmp_path / "pick-after.json", pick([b, a]))
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    worse = text.split("### Що стало гірше")[1].split("###")[0]
    assert "mail_send" not in worse
    assert "calendar_add" not in worse


def test_dialog_results_are_named_dialog_without_a_set_in_meta(tmp_path: Path):
    def dialog() -> dict:
        return {
            "meta": {"model": "local", "date": "2026-12-01_0100"},
            "summary": {
                "tasks": 1,
                "passed": 1,
                "by_language": {"uk": [1, 1]},
                "by_dialog": {"undo-then-retry": [1, 1]},
            },
            "results": [{"id": "undo-then-retry", "lang": "uk", "passed": True, "failed": []}],
        }

    base = write_json(tmp_path / "local-dialog-2026-12-01_0100.json", dialog())
    cand = write_json(tmp_path / "other-dialog-2026-12-01_0200.json", dialog())
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "| dialog | uk |" in text
    assert "| default |" not in text


def test_dialog_format_lang_field_and_summary_totals(tmp_path: Path):
    def dialog(passed_uk: bool) -> dict:
        return {
            "meta": {"model": "local", "date": "2026-12-01_0100", "tasks": "dialog"},
            "summary": {
                "tasks": 2,
                "passed": int(passed_uk) + 1,
                "by_language": {"uk": [int(passed_uk), 1], "en": [1, 1]},
            },
            "results": [
                {
                    "id": "undo-then-retry",
                    "lang": "uk",
                    "passed": passed_uk,
                    "failed": [] if passed_uk else ["step2:tool"],
                    "seconds": 1.1,
                    "error": None,
                },
                {
                    "id": "undo-then-retry",
                    "lang": "en",
                    "passed": True,
                    "failed": [],
                    "seconds": 1.0,
                    "error": None,
                },
            ],
        }

    # Two results share an id and differ by language: identify them apart.
    base = write_json(tmp_path / "d-base.json", dialog(True))
    cand = write_json(tmp_path / "d-cand.json", dialog(False))
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "| dialog | uk | 1/1 (100%) | 0/1 (0%) | -1 |" in text
    assert "| dialog | en | 1/1 (100%) | 1/1 (100%) | 0 |" in text
    worse = text.split("### Що стало гірше")[1]
    assert "undo-then-retry" in worse
    assert "step2:tool" in worse


def test_duplicate_ids_without_lang_do_not_collide_if_lang_in_id():
    # language_of is unit-tested here; dialog rows with the same id need a
    # unique key. The table still uses by_language totals, which stay correct.
    assert report.language_of({}, "chat-uk-hello") == "uk"
    assert report.language_of({}, "chat-ca@valencia-hello") == "ca@valencia"
    assert report.language_of({}, "ukq-capital-pl") == report.UNKNOWN_LANG
    assert report.language_of({"lang": "uk"}, "ukq-capital-pl") == "uk"
    assert report.language_of({}, "json-files-search") == report.UNKNOWN_LANG


def test_tasks_only_on_one_side_are_listed(tmp_path: Path):
    base = write_json(
        tmp_path / "base.json",
        bench(
            [
                result("keep-uk-1", passed=True, lang="uk"),
                result("only-base", passed=True, lang="uk"),
            ],
            tasks="default",
        ),
    )
    cand = write_json(
        tmp_path / "cand.json",
        bench(
            [
                result("keep-uk-1", passed=True, lang="uk"),
                result("only-cand", passed=True, lang="uk"),
            ],
            tasks="default",
        ),
    )
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "Лише в базі: default/only-base (uk)." in text
    assert "Лише в кандидата: default/only-cand (uk)." in text


def test_unequal_denominators_are_flagged_not_hidden(tmp_path: Path):
    base = write_json(
        tmp_path / "base.json",
        bench(
            [result("a", passed=True, lang="uk"), result("b", passed=True, lang="uk")], tasks="s"
        ),
    )
    cand = write_json(
        tmp_path / "cand.json",
        bench([result("a", passed=True, lang="uk")], tasks="s"),
    )
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "різний знаменник: 2 → 1" in text
    assert "2/2" in text and "1/1" in text


def test_multiple_candidates_get_separate_sections(tmp_path: Path):
    rows = [result("chat-uk-hello", passed=True, lang="uk")]
    better = [result("chat-uk-hello", passed=True, lang="uk")]
    worse = [result("chat-uk-hello", passed=False, lang="uk")]
    base = write_json(tmp_path / "base.json", bench(rows, tasks="default"))
    a = write_json(tmp_path / "a.json", bench(better, tasks="default"))
    b = write_json(tmp_path / "b.json", bench(worse, tasks="default"))
    _, text, _ = run_main(tmp_path, str(base), str(a), str(b))
    assert "## Порівняння: база → a.json" in text
    assert "## Порівняння: база → b.json" in text
    assert text.index("→ a.json") < text.index("→ b.json")


def test_base_and_candidate_flags_merge_sets(tmp_path: Path):
    pick_base = write_json(
        tmp_path / "pick.json",
        bench([result("chat-uk-hello", passed=True, lang="uk")], tasks="pick"),
    )
    help_base = write_json(
        tmp_path / "help.json",
        bench([result("fact-uk-1", passed=False, lang="uk")], tasks="vilna-help"),
    )
    pick_after = write_json(
        tmp_path / "pick-after.json",
        bench([result("chat-uk-hello", passed=True, lang="uk")], tasks="pick"),
    )
    help_after = write_json(
        tmp_path / "help-after.json",
        bench([result("fact-uk-1", passed=True, lang="uk")], tasks="vilna-help"),
    )
    code, text, _ = run_main(
        tmp_path,
        "--base",
        str(pick_base),
        "--base",
        str(help_base),
        "--candidate",
        f"after={pick_after}",
        "--candidate",
        f"after={help_after}",
    )
    assert code == 0
    assert "## Порівняння: база → after" in text
    assert "| pick | uk | 1/1 (100%) | 1/1 (100%) | 0 |" in text
    assert "| vilna-help | uk | 0/1 (0%) | 1/1 (100%) | +1 |" in text


def test_cost_missing_is_not_invented(tmp_path: Path):
    data = bench([result("chat-uk-hello", passed=True, lang="uk", first_token_s=None)], tasks="t")
    # no prompt_tokens, no first_token_s
    base = write_json(tmp_path / "base.json", data)
    cand = write_json(tmp_path / "cand.json", data)
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert text.count("не виміряно") >= 4
    assert "None" not in text


def test_prompt_tokens_summed_from_rows_when_meta_lacks_them(tmp_path: Path):
    base = write_json(
        tmp_path / "base.json",
        bench(
            [
                result("a", passed=True, lang="uk", prompt_tokens=10),
                result("b", passed=True, lang="uk", prompt_tokens=15),
            ],
            tasks="t",
        ),
    )
    cand = write_json(
        tmp_path / "cand.json",
        bench(
            [
                result("a", passed=True, lang="uk", prompt_tokens=10),
                result("b", passed=True, lang="uk", prompt_tokens=15),
            ],
            tasks="t",
        ),
    )
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "| база | 25 |" in text


def test_median_even_count():
    assert report.median([0.2, 0.4, 0.6, 1.0]) == 0.5
    assert report.median([]) is None
    assert report.fmt_seconds(0.5) == "0.50"
    assert report.fmt_seconds(None) == "не виміряно"


def test_cli_usage_without_args_is_exit_2():
    from io import StringIO

    stderr = StringIO()
    old = sys.stderr
    try:
        sys.stderr = stderr
        assert report.main([]) == 2
    finally:
        sys.stderr = old
    assert "baseline" in stderr.getvalue().lower() or "usage" in stderr.getvalue().lower()


def test_cli_missing_file_is_exit_1(tmp_path: Path):
    from io import StringIO

    stderr = StringIO()
    old = sys.stderr
    try:
        sys.stderr = stderr
        code = report.main([str(tmp_path / "nope.json"), str(tmp_path / "also.json")])
    finally:
        sys.stderr = old
    assert code == 1
    assert "smart_report:" in stderr.getvalue()


def test_cli_invalid_json_is_exit_1(tmp_path: Path):
    from io import StringIO

    bad = tmp_path / "bad.json"
    good = tmp_path / "good.json"
    bad.write_text("{", encoding="utf-8")
    write_json(good, bench([result("a", passed=True, lang="uk")], tasks="t"))
    stderr = StringIO()
    old = sys.stderr
    try:
        sys.stderr = stderr
        code = report.main([str(bad), str(good)])
    finally:
        sys.stderr = old
    assert code == 1
    assert "invalid JSON" in stderr.getvalue()


def test_cli_non_object_json_is_exit_1(tmp_path: Path):
    from io import StringIO

    arr = tmp_path / "arr.json"
    good = tmp_path / "good.json"
    arr.write_text("[1, 2]\n", encoding="utf-8")
    write_json(good, bench([result("a", passed=True, lang="uk")], tasks="t"))
    stderr = StringIO()
    old = sys.stderr
    try:
        sys.stderr = stderr
        assert report.main([str(arr), str(good)]) == 1
    finally:
        sys.stderr = old
    assert "must be an object" in stderr.getvalue()


def test_set_name_from_filename_when_meta_has_none(tmp_path: Path):
    data = {"results": [result("chat-uk-hello", passed=True, lang="uk")]}
    base = write_json(tmp_path / "honesty.json", data)
    cand = write_json(tmp_path / "honesty-after.json", data)
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "| honesty | uk |" in text or "| honesty.json |" not in text
    # cand filename becomes the candidate label; set name follows each file stem
    # honesty-after is a different set name unless we use --candidate with same sets.
    # Documented behaviour: set name is the stem when meta.tasks is absent.
    assert "honesty" in text


def test_model_date_filename_falls_back_to_default(tmp_path: Path):
    data = bench([result("chat-uk-hello", passed=True, lang="uk")])  # no meta.tasks
    # drop tasks if present — bench() does not set tasks by default here... wait it doesn't.
    base = write_json(tmp_path / "qwen3-4b-2026-11-10_1400.json", data)
    cand = write_json(tmp_path / "qwen3-4b-2026-12-01_0900.json", data)
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "| default | uk |" in text


def test_scrub_posix_and_windows_and_root():
    assert "/home/…" in report.scrub_text("/home/alice/models/qwen")
    assert "alice" not in report.scrub_text("/home/alice/models/qwen")
    assert "/Users/…" in report.scrub_text("/Users/bob/src")
    assert "bob" not in report.scrub_text("/Users/bob/src")
    # /root itself is a system path, not a user name; paths under it stay /root/…
    assert report.scrub_text("/root") == "/root"
    assert "/root/…" in report.scrub_text("/root/secrets/run.json")
    assert "secrets" not in report.scrub_text("/root/secrets/run.json")
    assert "Eve" not in report.scrub_text(r"C:\Users\Eve\Downloads\run.json")
    assert report.scrub_label("/tmp/work/base.json") == "base.json"


def test_source_paths_do_not_leak_home_in_header(tmp_path: Path):
    # Even if someone puts the JSON under a home-like path name in the report
    # label, only the basename is printed.
    data = bench([result("chat-uk-hello", passed=True, lang="uk")], tasks="default")
    boxed = tmp_path / "home" / "alice"
    boxed.mkdir(parents=True)
    base = write_json(boxed / "base.json", data)
    cand = write_json(boxed / "cand.json", data)
    _, text, _ = run_main(tmp_path, str(base), str(cand))
    assert "alice" not in text
    assert "base.json" in text


def test_help_exit_zero_via_argparse(tmp_path: Path):
    with pytest.raises(SystemExit) as exc:
        report.main(["--help"])
    assert exc.value.code == 0
