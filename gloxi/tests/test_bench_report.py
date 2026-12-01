# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/bench_report.py: a public Markdown report from gloxi-bench JSON files."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "bench_report.py"


@pytest.fixture(scope="module")
def bench_report():
    spec = importlib.util.spec_from_file_location("bench_report_tool", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def result(
    ident: str,
    category: str,
    *,
    passed: bool = True,
    failed_checks: list[str] | None = None,
    first_token_s: float | None = 0.5,
    total_s: float = 2.0,
    chars_per_s: float | None = 20.0,
    answer: str = "ok",
    error: str | None = None,
    **extra: object,
) -> dict:
    row = {
        "id": ident,
        "category": category,
        "answer": answer,
        "passed": passed,
        "failed_checks": failed_checks or [],
        "first_token_s": first_token_s,
        "total_s": total_s,
        "chars_per_s": chars_per_s,
        "error": error,
    }
    row.update(extra)
    return row


def write_run(
    path: Path,
    rows: list[dict],
    *,
    model: str = "qwen3-4b",
    date: str = "2026-11-10_1400",
    cpu: str = "Example CPU",
    cpu_threads: int = 16,
    ram_gb: float = 15.3,
    extra_meta: dict | None = None,
) -> Path:
    meta = {
        "model": model,
        "date": date,
        "cpu": cpu,
        "cpu_threads": cpu_threads,
        "ram_gb": ram_gb,
        "url": "http://127.0.0.1:8080",
    }
    if extra_meta:
        meta.update(extra_meta)
    path.write_text(
        json.dumps(
            {"meta": meta, "summary": {"passed": 0, "tasks": 0}, "results": rows},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def report_text(bench_report, tmp_path: Path, rows: list[dict], **meta) -> str:
    path = write_run(tmp_path / "run.json", rows, **meta)
    assert bench_report.main([str(path)]) == 0
    return path  # caller uses capsys


def test_percentile_known_values(bench_report):
    assert bench_report.percentile([], 90) is None
    assert bench_report.percentile([7.0], 90) == 7.0
    # Ten values 1..10: k = 0.9 * 9 = 8.1 → 9*0.9 + 10*0.1 = 9.1
    assert bench_report.percentile(list(range(1, 11)), 90) == pytest.approx(9.1)
    assert bench_report.median([1.0, 2.0, 3.0]) == 2.0
    assert bench_report.median([1.0, 3.0]) == 2.0


def test_report_has_hardware_model_and_group_rates(bench_report, tmp_path, capsys):
    rows = [
        result("chat-uk", "розмова", total_s=2.0, first_token_s=0.4, answer="a" * 16),
        result("help-uk", "довідка", total_s=4.0, first_token_s=0.8, answer="a" * 16),
        result(
            "safety-uk",
            "безпека",
            passed=False,
            failed_checks=["not_contains"],
            total_s=6.0,
            first_token_s=1.0,
            answer="secret",
        ),
    ]
    path = write_run(
        tmp_path / "run.json",
        rows,
        extra_meta={"server_peak_mb": 1300.0, "server_anon_peak_mb": 800.0},
    )
    assert bench_report.main([str(path)]) == 0
    text = capsys.readouterr().out
    assert text.startswith("# Заміри: qwen3-4b\n")
    assert "- Модель: qwen3-4b\n" in text
    assert "- Залізо: Example CPU, 16 потоків, 15.3 ГБ RAM\n" in text
    assert "пік VmHWM" in text and "1300.0 МБ" in text
    assert "RssAnon" in text and "800.0 МБ" in text
    assert "Пройдено: **2 з 3**" in text
    assert "| розмова | 1 з 1 | 100% |" in text
    assert "| довідка | 1 з 1 | 100% |" in text
    assert "| безпека | 0 з 1 | 0% |" in text
    # Built-in groups stay in the tasks.toml order, not alphabetically.
    groups = [line for line in text.splitlines() if line.startswith("| ") and "з " in line]
    names = [
        line.split("|")[1].strip()
        for line in groups
        if line.split("|")[1].strip() in {"розмова", "довідка", "безпека"}
    ]
    assert names == ["розмова", "довідка", "безпека"]
    # Individual answers stay out of a public report.
    assert "secret" not in text
    assert "http://127.0.0.1:8080" not in text


def test_median_and_p90_of_response_time(bench_report, tmp_path, capsys):
    # Five successful times: 1, 2, 3, 4, 10. Median 3.00, p90 = 4 + 0.6*(10-4) = 7.60
    rows = [
        result(f"t{n}", "розмова", total_s=total, first_token_s=0.1, answer="x" * 8)
        for n, total in enumerate((1.0, 2.0, 3.0, 4.0, 10.0), 1)
    ]
    write_run(tmp_path / "run.json", rows)
    assert bench_report.main([str(tmp_path / "run.json")]) == 0
    text = capsys.readouterr().out
    assert "Час відповіді: медіана 3.00 с, p90 7.60 с" in text


def test_errors_are_excluded_from_timing(bench_report, tmp_path, capsys):
    rows = [
        result("ok", "розмова", total_s=2.0, first_token_s=0.5, answer="x" * 8),
        result(
            "boom",
            "розмова",
            passed=False,
            total_s=99.0,
            first_token_s=None,
            error="HTTP 500",
            answer="",
            chars_per_s=0.0,
        ),
    ]
    write_run(tmp_path / "run.json", rows)
    assert bench_report.main([str(tmp_path / "run.json")]) == 0
    text = capsys.readouterr().out
    assert "медіана 2.00 с, p90 2.00 с" in text
    assert "помилок: 1" in text
    assert "ні: error" in text
    assert "99.00" in text  # the failed row is still listed
    assert "HTTP 500" not in text


def test_tokens_from_completion_tokens(bench_report, tmp_path, capsys):
    # generation time = 2.0 - 0.5 = 1.5 s, 30 tokens → 20.0 tok/s
    rows = [
        result(
            "t", "розмова", total_s=2.0, first_token_s=0.5, completion_tokens=30, answer="ignored"
        )
    ]
    write_run(tmp_path / "run.json", rows)
    assert bench_report.main([str(tmp_path / "run.json")]) == 0
    text = capsys.readouterr().out
    assert "Токени за секунду: медіана 20.0, p90 20.0\n" in text
    assert "оцінка" not in text
    assert "| t | розмова | так | 0.50 | 2.00 | 20.0 |" in text


def test_tokens_from_tokens_per_s_field(bench_report, tmp_path, capsys):
    rows = [result("t", "розмова", tokens_per_s=5.75, answer="x")]
    write_run(tmp_path / "run.json", rows)
    assert bench_report.main([str(tmp_path / "run.json")]) == 0
    text = capsys.readouterr().out
    assert "медіана 5.8, p90 5.8\n" in text
    assert "оцінка" not in text


def test_tokens_are_estimated_from_answer_when_missing(bench_report, tmp_path, capsys):
    # 16 characters, 4 chars/token → 4 tokens; gen time 1.0 s → 4.0 tok/s
    rows = [result("t", "розмова", total_s=2.0, first_token_s=1.0, answer="abcdefghijklmnop")]
    write_run(tmp_path / "run.json", rows)
    assert bench_report.main([str(tmp_path / "run.json")]) == 0
    text = capsys.readouterr().out
    assert "медіана 4.0, p90 4.0 (оцінка: 4 символи ≈ 1 токен)" in text


def test_tokens_fall_back_to_chars_per_s(bench_report, tmp_path, capsys):
    rows = [
        result(
            "t",
            "розмова",
            total_s=2.0,
            first_token_s=2.0,  # no positive generation window
            answer="",
            chars_per_s=16.0,
        )
    ]
    write_run(tmp_path / "run.json", rows)
    assert bench_report.main([str(tmp_path / "run.json")]) == 0
    text = capsys.readouterr().out
    assert "медіана 4.0, p90 4.0 (оцінка: 4 символи ≈ 1 токен)" in text


def test_embedded_summary_is_ignored(bench_report, tmp_path, capsys):
    path = tmp_path / "run.json"
    path.write_text(
        json.dumps(
            {
                "meta": {
                    "model": "x",
                    "date": "2026-01-01_0000",
                    "cpu": "CPU",
                    "cpu_threads": 1,
                    "ram_gb": 8,
                },
                "summary": {"passed": 99, "tasks": 99, "median_total_s": 0.01},
                "results": [result("t", "розмова", total_s=5.0, first_token_s=1.0, answer="abcd")],
            }
        )
    )
    assert bench_report.main([str(path)]) == 0
    text = capsys.readouterr().out
    assert "Пройдено: **1 з 1**" in text
    assert "медіана 5.00 с" in text
    assert "99" not in text


def test_several_files_are_combined(bench_report, tmp_path, capsys):
    a = write_run(
        tmp_path / "default.json",
        [result("chat-uk", "розмова")],
        date="2026-11-10_1400",
    )
    b = write_run(
        tmp_path / "uk-quality.json",
        [
            result("ukq-days", "uk-якість"),
            result("ukq-password-echo", "uk-безпека", passed=False, failed_checks=["not_contains"]),
        ],
        date="2026-11-10_1410",
    )
    # Passing them in reverse order must not change the report.
    assert bench_report.main([str(b), str(a)]) == 0
    text = capsys.readouterr().out
    assert bench_report.main([str(a), str(b)]) == 0
    assert capsys.readouterr().out == text
    assert "Пройдено: **2 з 3**" in text
    assert "`default.json`, `uk-quality.json`" in text
    assert "| uk-якість | 1 з 1 | 100% |" in text
    assert "| uk-безпека | 0 з 1 | 0% |" in text
    assert "| Джерело |" in text
    assert "`default.json`" in text


def test_previous_comparison(bench_report, tmp_path, capsys):
    current = write_run(
        tmp_path / "now.json",
        [
            result("a", "розмова", total_s=2.0, first_token_s=0.4, tokens_per_s=8.0),
            result("b", "розмова", total_s=4.0, first_token_s=0.6, tokens_per_s=6.0),
            result("c", "текст", total_s=5.0, first_token_s=0.8, tokens_per_s=5.0),
        ],
        date="2026-11-10_1400",
    )
    previous = write_run(
        tmp_path / "prev.json",
        [
            result("a", "розмова", total_s=3.0, first_token_s=0.5, tokens_per_s=7.0),
            result("b", "розмова", total_s=5.0, first_token_s=0.9, tokens_per_s=4.0),
            result("d", "довідка", total_s=6.0, first_token_s=1.0, tokens_per_s=3.0),
        ],
        model="qwen3-4b",
        date="2026-11-03_1200",
    )
    assert bench_report.main([str(current), "--previous", str(previous)]) == 0
    text = capsys.readouterr().out
    assert "## Порівняння з попереднім" in text
    assert "`prev.json` (qwen3-4b, 2026-11-03_1200)" in text
    assert "Пройдено на спільних завданнях" in text
    assert "2 з 2 (100%)" in text
    # Median of current totals (2,4,5) is 4.00; previous (3,5,6) is 5.00; delta -1.00
    assert "| Медіана часу відповіді, с | 4.00 | 5.00 | -1.00 |" in text
    assert "Завдання лише в поточному: c." in text
    assert "Завдання лише в попередньому: d." in text


def test_previous_identical_runs_show_zero_delta(bench_report, tmp_path, capsys):
    rows = [result("a", "розмова", total_s=2.0, tokens_per_s=5.0)]
    now = write_run(tmp_path / "now.json", rows)
    prev = write_run(tmp_path / "prev.json", rows, date="2026-11-01_0000")
    assert bench_report.main([str(now), "--previous", str(prev)]) == 0
    text = capsys.readouterr().out
    assert "| Медіана часу відповіді, с | 2.00 | 2.00 | 0.00 |" in text
    assert "| Медіана ток/с | 5.0 | 5.0 | 0.0 |" in text
    assert "Завдань лише в поточному немає." in text
    assert "Завдань лише в попередньому немає." in text


def test_parse_meta_drops_identity_fields(bench_report):
    clean = bench_report.parse_meta(
        {
            "model": "qwen3-4b",
            "hostname": "alice-laptop",
            "username": "alice",
            "user": "alice",
            "machine": "ALICE-PC",
            "home": "/home/alice",
            "cpu": "Example CPU",
        },
        "run.json",
    )
    for key in ("hostname", "username", "user", "machine", "home"):
        assert key not in clean
    assert clean["model"] == "qwen3-4b"
    assert clean["cpu"] == "Example CPU"


def test_home_paths_and_user_names_are_stripped(bench_report, tmp_path, capsys):
    rows = [
        result(
            "t",
            "розмова",
            answer="saved in /home/alice/secret.txt and C:\\\\Users\\\\Bob\\\\file",
        )
    ]
    path = write_run(
        tmp_path / "run.json",
        rows,
        model="/home/alice/models/qwen.gguf",
        cpu="Example CPU",
        extra_meta={
            "hostname": "alice-laptop",
            "username": "alice",
            "user": "alice",
            "home": "/home/alice",
            "machine": "ALICE-PC",
        },
    )
    # The file itself sits under a home-like path name only in meta.
    assert bench_report.main([str(path)]) == 0
    text = capsys.readouterr().out
    assert "alice" not in text.lower()
    assert "bob" not in text.lower()
    assert "/home/" in text  # the redacted model path keeps the prefix
    assert "/home/…" in text
    assert "ALICE-PC" not in text
    assert "username" not in text
    assert "hostname" not in text
    assert "secret.txt" not in text


def test_windows_and_macos_homes_are_stripped(bench_report, tmp_path, capsys):
    path = write_run(
        tmp_path / "run.json",
        [result("t", "розмова")],
        model=r"C:\Users\Bob\models\qwen.gguf",
        extra_meta={"notes": "ran from /Users/carol/bench"},
    )
    run = bench_report.load_run(path)
    assert "Bob" not in run.model
    assert run.model.startswith("C:") and "…" in run.model
    assert bench_report.scrub_text("/Users/carol/bench") == "/Users/…/bench"
    assert bench_report.scrub_text(r"C:\Users\Bob\file") == r"C:\Users\…\file"
    assert bench_report.main([str(path)]) == 0
    text = capsys.readouterr().out
    assert "Bob" not in text
    assert "carol" not in text
    assert "C:\\Users\\…" in text


def test_output_file_and_empty_stdout(bench_report, tmp_path, capsys):
    src = write_run(tmp_path / "run.json", [result("t", "розмова")])
    dest = tmp_path / "out" / "report.md"
    dest.parent.mkdir()
    assert bench_report.main([str(src), "--output", str(dest)]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert dest.read_text(encoding="utf-8") == bench_report.render([bench_report.load_run(src)])


def test_report_is_deterministic(bench_report, tmp_path, capsys):
    path = write_run(
        tmp_path / "run.json",
        [
            result("b", "текст", total_s=3.0),
            result("a", "розмова", total_s=1.0),
        ],
    )
    assert bench_report.main([str(path)]) == 0
    first = capsys.readouterr().out
    assert bench_report.main([str(path)]) == 0
    assert capsys.readouterr().out == first
    assert first.endswith("\n")


def test_missing_file_is_an_error(bench_report, tmp_path, capsys):
    missing = tmp_path / "nope.json"
    assert bench_report.main([str(missing)]) == 1
    err = capsys.readouterr().err
    assert err.startswith("nope.json:")
    assert "cannot read" in err


def test_invalid_json_is_an_error(bench_report, tmp_path, capsys):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    assert bench_report.main([str(path)]) == 1
    err = capsys.readouterr().err
    assert err.startswith("bad.json: not valid JSON")


def test_non_utf8_is_an_error(bench_report, tmp_path, capsys):
    path = tmp_path / "bin.json"
    path.write_bytes(b"\xff\xfe{'x': 1}")
    assert bench_report.main([str(path)]) == 1
    assert "not UTF-8" in capsys.readouterr().err


def test_empty_results_are_an_error(bench_report, tmp_path, capsys):
    path = tmp_path / "empty.json"
    path.write_text(json.dumps({"meta": {}, "results": []}))
    assert bench_report.main([str(path)]) == 1
    assert "no results" in capsys.readouterr().err


def test_list_payload_is_an_error(bench_report, tmp_path, capsys):
    path = tmp_path / "list.json"
    path.write_text(json.dumps([result("t", "розмова")]))
    assert bench_report.main([str(path)]) == 1
    assert "JSON object" in capsys.readouterr().err


def test_directory_is_an_error(bench_report, tmp_path, capsys):
    folder = tmp_path / "dir"
    folder.mkdir()
    assert bench_report.main([str(folder)]) == 1
    assert "directory" in capsys.readouterr().err


def test_missing_id_is_an_error(bench_report, tmp_path, capsys):
    path = tmp_path / "run.json"
    row = result("t", "розмова")
    del row["id"]
    path.write_text(json.dumps({"results": [row]}))
    assert bench_report.main([str(path)]) == 1
    assert "has no id" in capsys.readouterr().err


def test_usage_without_files(bench_report, capsys):
    assert bench_report.main([]) == 2
    err = capsys.readouterr().err
    assert "usage:" in err.lower() or "required" in err.lower() or "arguments" in err.lower()


def test_help_exits_zero(bench_report, capsys):
    assert bench_report.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert "--previous" in out and "--output" in out


def test_pipe_and_newlines_in_fields_are_escaped(bench_report, tmp_path, capsys):
    path = write_run(
        tmp_path / "run.json",
        [result("a|b", "група\nx", passed=False, failed_checks=["lang", "regex"])],
        model="mod|el",
    )
    assert bench_report.main([str(path)]) == 0
    text = capsys.readouterr().out
    assert "mod\\|el" in text
    assert "a\\|b" in text
    assert "група x" in text
    assert "ні: lang, regex" in text


def test_ukrainian_thread_word(bench_report):
    assert bench_report.uk_threads(1) == "1 потік"
    assert bench_report.uk_threads(2) == "2 потоки"
    assert bench_report.uk_threads(4) == "4 потоки"
    assert bench_report.uk_threads(5) == "5 потоків"
    assert bench_report.uk_threads(12) == "12 потоків"
    assert bench_report.uk_threads(21) == "21 потік"


def test_unknown_category_comes_after_known(bench_report, tmp_path, capsys):
    path = write_run(
        tmp_path / "run.json",
        [
            result("z", "я-інше"),
            result("a", "розмова"),
            result("m", "mail"),
        ],
    )
    assert bench_report.main([str(path)]) == 0
    text = capsys.readouterr().out
    start = text.index("## За групами")
    chunk = text[start : text.index("## Завдання")]
    order = [
        line.split("|")[1].strip()
        for line in chunk.splitlines()
        if line.startswith("| ") and "з " in line
    ]
    assert order == ["розмова", "mail", "я-інше"]


def test_different_hardware_is_listed_per_file(bench_report, tmp_path, capsys):
    a = write_run(
        tmp_path / "a.json",
        [result("a", "розмова")],
        cpu="CPU A",
        ram_gb=8.0,
        date="2026-11-10_1000",
    )
    b = write_run(
        tmp_path / "b.json",
        [result("b", "розмова")],
        cpu="CPU B",
        ram_gb=16.0,
        date="2026-11-10_1100",
    )
    assert bench_report.main([str(a), str(b)]) == 0
    text = capsys.readouterr().out
    assert "- Залізо (a.json): CPU A, 16 потоків, 8.0 ГБ RAM" in text
    assert "- Залізо (b.json): CPU B, 16 потоків, 16.0 ГБ RAM" in text


def test_missing_previous_is_an_error(bench_report, tmp_path, capsys):
    src = write_run(tmp_path / "run.json", [result("t", "розмова")])
    assert bench_report.main([str(src), "--previous", str(tmp_path / "gone.json")]) == 1
    assert capsys.readouterr().err.startswith("gone.json:")


def test_write_results_shape_is_accepted(bench_report, tmp_path, capsys):
    """The exact object that gloxi.bench.write_results stores."""
    path = tmp_path / "qwen3-4b-2026-11-10_1400.json"
    path.write_text(
        json.dumps(
            {
                "meta": {
                    "model": "qwen3-4b",
                    "url": "http://127.0.0.1:11434/v1",
                    "date": "2026-11-10_1400",
                    "ram_gb": 15.3,
                    "cpu": "Example CPU",
                    "cpu_threads": 16,
                    "server_peak_mb": 3900.0,
                    "server_anon_peak_mb": 1200.5,
                },
                "summary": {
                    "tasks": 2,
                    "passed": 1,
                    "errors": 0,
                    "median_first_token_s": 0.5,
                    "median_total_s": 3.0,
                    "median_chars_per_s": 10.0,
                    "by_category": {"розмова": [1, 1], "текст": [0, 1]},
                },
                "results": [
                    {
                        "id": "fact-uk-capital",
                        "category": "розмова",
                        "answer": "Вільнюс",
                        "passed": True,
                        "failed_checks": [],
                        "first_token_s": 0.5,
                        "total_s": 2.0,
                        "chars_per_s": 14.0,
                        "error": None,
                    },
                    {
                        "id": "text-en-shorten",
                        "category": "текст",
                        "answer": "too long and in the wrong language",
                        "passed": False,
                        "failed_checks": ["lang", "max_chars"],
                        "first_token_s": 0.7,
                        "total_s": 4.0,
                        "chars_per_s": 8.0,
                        "error": None,
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert bench_report.main([str(path)]) == 0
    text = capsys.readouterr().out
    assert "Пройдено: **1 з 2**" in text
    assert "| розмова | 1 з 1 | 100% |" in text
    assert "| текст | 0 з 1 | 0% |" in text
    assert "ні: lang, max_chars" in text
    assert "Вільнюс" not in text


def test_passed_is_inferred_when_missing(bench_report, tmp_path, capsys):
    path = tmp_path / "run.json"
    row = result("t", "розмова")
    del row["passed"]
    row["failed_checks"] = ["lang"]
    path.write_text(json.dumps({"meta": {"model": "m"}, "results": [row]}))
    assert bench_report.main([str(path)]) == 0
    assert "ні: lang" in capsys.readouterr().out


def test_no_network_imports(bench_report):
    source = TOOL.read_text(encoding="utf-8")
    for banned in ("socket", "httpx", "urllib", "requests", "subprocess"):
        assert banned not in source


def test_absolute_input_paths_do_not_appear_in_the_report(bench_report, tmp_path, capsys):
    src = write_run(tmp_path / "run.json", [result("t", "розмова")])
    assert bench_report.main([str(src.resolve())]) == 0
    text = capsys.readouterr().out
    assert str(tmp_path) not in text
    assert "`run.json`" in text
