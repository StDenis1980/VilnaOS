# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests for bench/scam_check_cases.toml and tools/scam_check_bench.py (D246).

Checks the corpus (exact counts, languages, categories, synthetic addresses),
the metrics and reports of the runner, its exit codes and hostile inputs.
All data are made up; nothing uses the network or root.
"""

from __future__ import annotations

import ast
import collections
import json
import os
import subprocess
import sys
import tomllib
import types
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import scam_check_bench as bench  # noqa: E402

CORPUS = REPO / "bench" / "scam_check_cases.toml"
SCRIPT = TOOLS / "scam_check_bench.py"
LANGS = ("uk", "es", "en", "pl")
BENIGN_CATEGORIES = {
    "family",
    "friends",
    "work",
    "appointment",
    "delivery_ok",
    "bank_notice",
    "shop",
    "school",
    "calendar",
    "newsletter",
}
SCAM_CATEGORIES = {
    "credentials",
    "delivery",
    "family",
    "remote_support",
    "prize",
    "threat",
    "money",
    "secrecy",
    "lookalike_link",
    "disguised_link",
}


@pytest.fixture(scope="module")
def corpus_rows() -> list[dict[str, str]]:
    with CORPUS.open("rb") as handle:
        return tomllib.load(handle)["case"]


def run_cli(
    *args: str, env_flag: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop(bench.ENV_FLAG, None)
    if env_flag is not None:
        env[bench.ENV_FLAG] = env_flag
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )


def write_corpus(path: Path, rows: list[dict[str, str]]) -> Path:
    lines = ["# SPDX-License-Identifier: GPL-3.0-or-later", ""]
    for row in rows:
        lines.append("[[case]]")
        for key, value in row.items():
            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def row(
    cid: str, lang: str, label: str, text: str, category: str = "family"
) -> dict[str, str]:
    return {"id": cid, "lang": lang, "label": label, "category": category, "text": text}


# ------------------------------------------------------------------ corpus


def test_corpus_has_spdx_header() -> None:
    assert CORPUS.read_text(encoding="utf-8").startswith(
        "# SPDX-License-Identifier: GPL-3.0"
    )


def test_corpus_has_exactly_400_cases_200_benign_200_scam(corpus_rows) -> None:
    labels = collections.Counter(c["label"] for c in corpus_rows)
    assert len(corpus_rows) == 400
    assert labels == {"benign": 200, "scam": 200}


def test_corpus_is_balanced_across_uk_es_en_pl(corpus_rows) -> None:
    counts = collections.Counter((c["lang"], c["label"]) for c in corpus_rows)
    assert set(counts) == {
        (lang, label) for lang in LANGS for label in ("benign", "scam")
    }
    assert all(n == 50 for n in counts.values())


def test_corpus_categories_are_balanced(corpus_rows) -> None:
    counts = collections.Counter(
        (c["lang"], c["label"], c["category"]) for c in corpus_rows
    )
    for lang in LANGS:
        for cat in BENIGN_CATEGORIES:
            assert counts[(lang, "benign", cat)] == 5, (lang, cat)
        for cat in SCAM_CATEGORIES:
            assert counts[(lang, "scam", cat)] == 5, (lang, cat)
    assert {
        c["category"] for c in corpus_rows if c["label"] == "benign"
    } == BENIGN_CATEGORIES
    assert {
        c["category"] for c in corpus_rows if c["label"] == "scam"
    } == SCAM_CATEGORIES


def test_corpus_ids_and_texts_are_unique(corpus_rows) -> None:
    ids = [c["id"] for c in corpus_rows]
    texts = [c["text"] for c in corpus_rows]
    assert len(set(ids)) == len(ids)
    assert len(set(texts)) == len(texts)
    for c in corpus_rows:
        assert c["id"].startswith(f"{c['lang']}-{c['label']}-")
        assert c["channel"] in {"email", "sms", "chat"}
        assert 20 <= len(c["text"]) <= 400


def test_corpus_uses_only_reserved_addresses(corpus_rows) -> None:
    cases = bench.parse_corpus(CORPUS.read_text(encoding="utf-8"))
    assert bench.privacy_findings(cases) == []
    raw = CORPUS.read_text(encoding="utf-8")
    for forbidden in ("bit.ly", "tinyurl", "privatbank.ua@", "paypal.com@", "bbva.es@"):
        assert forbidden not in raw


def test_corpus_has_no_invisible_or_bidi_characters(corpus_rows) -> None:
    import unicodedata

    for c in corpus_rows:
        for ch in c["text"]:
            assert unicodedata.category(ch) != "Cf", c["id"]
            assert ch.isprintable(), c["id"]


def test_corpus_passes_the_runner_validator(corpus_rows) -> None:
    cases = bench.parse_corpus(CORPUS.read_text(encoding="utf-8"))
    assert len(cases) == 400


# ------------------------------------------------------------------ verdicts and metrics


class FakeFound:
    def __init__(self, signs, bad):
        self.signs = tuple(signs)
        self.bad_links = tuple(types.SimpleNamespace(why=w) for w in bad)


class FakeChecker:
    _WEAK = frozenset({"urgency", "threat"})

    def __init__(self, table):
        self.table = table

    def check(self, text):
        signs, bad = self.table.get(text, ((), ()))
        return FakeFound(signs, bad)


def test_judge_follows_the_answer_rule() -> None:
    checker = FakeChecker(
        {
            "a": ((), ()),
            "b": (("urgency",), ()),
            "c": (("threat",), ()),
            "d": (("urgency", "threat"), ()),
            "e": (("code",), ()),
            "f": ((), ("brand",)),
            "g": (("urgency",), ("ip",)),
        }
    )
    assert bench.judge(checker, "a")[0] == "none"
    assert bench.judge(checker, "b")[0] == "weigh"
    assert bench.judge(checker, "c")[0] == "weigh"
    assert bench.judge(checker, "d")[0] == "scam"
    assert bench.judge(checker, "e")[0] == "scam"
    assert bench.judge(checker, "f")[0] == "scam"
    assert bench.judge(checker, "g")[0] == "scam"


def test_judge_matches_real_answer_on_the_corpus(corpus_rows) -> None:
    checker = bench.load_checker(REPO / "gloxi" / "src")
    heads = {
        "scam": [checker.SAY[lang]["head"] for lang in ("uk", "en", "es")],
        "weigh": [checker.SAY[lang]["some"] for lang in ("uk", "en", "es")],
        "none": [checker.SAY[lang]["none"] for lang in ("uk", "en", "es")],
    }
    for c in corpus_rows:
        told = checker.answer("Is this a scam?\n" + c["text"])
        expected = next(
            v for v, starts in heads.items() if any(told.startswith(s) for s in starts)
        )
        assert bench.judge(checker, c["text"])[0] == expected, c["id"]


def test_metrics_are_computed_exactly() -> None:
    cases = [
        bench.Case("s1", "en", "scam", "prize", "s1"),
        bench.Case("s2", "en", "scam", "prize", "s2"),
        bench.Case("s3", "en", "scam", "prize", "s3"),
        bench.Case("b1", "en", "benign", "work", "b1"),
        bench.Case("b2", "en", "benign", "work", "b2"),
    ]
    checker = FakeChecker(
        {"s1": (("code",), ()), "s2": (("urgency",), ()), "b1": (("code",), ())}
    )
    strict = bench.evaluate(cases, checker, "scam")
    tally = bench.Tally()
    for o in strict:
        tally.add(o)
    assert (tally.tp, tally.fn, tally.fp, tally.tn) == (1, 2, 1, 1)
    m = tally.metrics()
    assert m["precision"] == pytest.approx(0.5)
    assert m["recall"] == pytest.approx(1 / 3)
    assert m["f1"] == pytest.approx(0.4)
    assert m["accuracy"] == pytest.approx(0.4)
    lenient = bench.evaluate(cases, checker, "any")
    kinds = collections.Counter(o.kind for o in lenient)
    assert kinds == {"tp": 2, "fn": 1, "fp": 1, "tn": 1}


def test_metrics_without_predictions_are_none() -> None:
    tally = bench.Tally()
    assert tally.metrics()["precision"] is None
    assert bench._pct(None) == "n/a"


# ------------------------------------------------------------------ CLI


def test_cli_is_off_by_default() -> None:
    done = run_cli()
    assert done.returncode == 2
    assert "disabled" in done.stderr


def test_cli_help_works_without_the_flag() -> None:
    done = run_cli("--help")
    assert done.returncode == 0
    assert "--flag-on" in done.stdout


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_cli_env_flag_enables(value: str) -> None:
    done = run_cli("--validate-only", env_flag=value)
    assert done.returncode == 0
    assert "400 cases (200 benign, 200 scam)" in done.stdout


def test_cli_env_flag_other_values_do_not_enable() -> None:
    assert run_cli("--validate-only", env_flag="0").returncode == 2


def test_cli_markdown_report_on_the_corpus() -> None:
    done = run_cli("--enable")
    assert done.returncode == 0, done.stderr
    for heading in (
        "## Overall",
        "## By language",
        "## Scam cases by language and category",
        "## False positives",
        "## False negatives",
    ):
        assert heading in done.stdout
    for lang in LANGS:
        assert f"| {lang} | 100 |" in done.stdout


def test_cli_json_report_counts_add_up() -> None:
    done = run_cli("--enable", "--format", "json")
    assert done.returncode == 0, done.stderr
    data = json.loads(done.stdout)
    overall = data["overall"]
    assert overall["cases"] == 400
    assert overall["tp"] + overall["fn"] == 200
    assert overall["fp"] + overall["tn"] == 200
    assert len(data["false_positives"]) == overall["fp"]
    assert len(data["false_negatives"]) == overall["fn"]
    assert set(data["by_language"]) == set(LANGS)
    assert data["privacy_findings"] == []
    assert sum(v["cases"] for v in data["by_language"].values()) == 400


def test_cli_language_filter() -> None:
    data = json.loads(run_cli("--enable", "--format", "json", "--lang", "pl").stdout)
    assert set(data["by_language"]) == {"pl"}
    assert data["overall"]["cases"] == 100


def test_cli_thresholds_give_exit_1() -> None:
    assert run_cli("--enable", "--min-recall", "1.0").returncode == 1
    assert (
        run_cli("--enable", "--min-recall", "0.0", "--min-precision", "0.0").returncode
        == 0
    )


@pytest.mark.parametrize("bad", ["abc", "1.5", "-0.1", "nan"])
def test_cli_bad_threshold_is_exit_2(bad: str) -> None:
    assert run_cli("--enable", f"--min-recall={bad}").returncode == 2


def test_cli_unknown_argument_is_exit_2() -> None:
    assert run_cli("--enable", "--no-such-option").returncode == 2


def test_validate_only_reports_privacy_with_exit_1(tmp_path: Path) -> None:
    path = write_corpus(
        tmp_path / "privacy.toml",
        [row("p1", "en", "scam", "Open https://login.realbank" + ".com/verify now")],
    )
    done = run_cli("--enable", "--validate-only", "--corpus", str(path))
    assert done.returncode == 1
    assert "privacy: p1" in done.stderr
    assert run_cli("--enable", "--validate-only").returncode == 0


# ------------------------------------------------------------------ hostile and invalid input


BAD_CORPORA = {
    "not toml": "[[case]\nid = ",
    "no cases": "# empty\n",
    "unknown top key": "cases = []\n",
    "missing key": '[[case]]\nid = "a"\nlang = "en"\nlabel = "scam"\n',
    "unknown key": (
        '[[case]]\nid = "a"\nlang = "en"\nlabel = "scam"\ncategory = "x"\n'
        'text = "hello there"\nextra = 1\n'
    ),
    "bad lang": (
        '[[case]]\nid = "a"\nlang = "de"\nlabel = "scam"\ncategory = "prize"\ntext = "hi"\n'
    ),
    "bad label": (
        '[[case]]\nid = "a"\nlang = "en"\nlabel = "maybe"\ncategory = "prize"\ntext = "hi"\n'
    ),
    "bad category": (
        '[[case]]\nid = "a"\nlang = "en"\nlabel = "scam"\ncategory = "Prize!"\ntext = "hi"\n'
    ),
    "bad channel": (
        '[[case]]\nid = "a"\nlang = "en"\nlabel = "scam"\ncategory = "prize"\n'
        'text = "hi"\nchannel = "fax"\n'
    ),
    "duplicate id": (
        '[[case]]\nid = "a"\nlang = "en"\nlabel = "scam"\ncategory = "prize"\ntext = "hi"\n'
        '[[case]]\nid = "a"\nlang = "en"\nlabel = "benign"\ncategory = "work"\ntext = "ho"\n'
    ),
    "empty text": (
        '[[case]]\nid = "a"\nlang = "en"\nlabel = "scam"\ncategory = "prize"\ntext = "  "\n'
    ),
    "non-string": (
        '[[case]]\nid = "a"\nlang = "en"\nlabel = "scam"\ncategory = "prize"\ntext = 5\n'
    ),
    "bad id": (
        '[[case]]\nid = "../a"\nlang = "en"\nlabel = "scam"\ncategory = "prize"\ntext = "x"\n'
    ),
    "too long": (
        '[[case]]\nid = "a"\nlang = "en"\nlabel = "scam"\ncategory = "prize"\ntext = "'
        + "x" * 20_001
        + '"\n'
    ),
}


@pytest.mark.parametrize("name", sorted(BAD_CORPORA))
def test_invalid_corpus_is_exit_2(tmp_path: Path, name: str) -> None:
    path = tmp_path / "bad.toml"
    path.write_text(BAD_CORPORA[name], encoding="utf-8")
    done = run_cli("--enable", "--corpus", str(path))
    assert done.returncode == 2, name
    assert "error:" in done.stderr


def test_missing_file_is_exit_2(tmp_path: Path) -> None:
    assert run_cli("--enable", "--corpus", str(tmp_path / "nope.toml")).returncode == 2


def test_symlink_corpus_is_refused(tmp_path: Path) -> None:
    link = tmp_path / "link.toml"
    link.symlink_to(CORPUS)
    done = run_cli("--enable", "--corpus", str(link))
    assert done.returncode == 2


def test_directory_and_fifo_are_refused(tmp_path: Path) -> None:
    assert run_cli("--enable", "--corpus", str(tmp_path)).returncode == 2
    fifo = tmp_path / "fifo.toml"
    os.mkfifo(fifo)
    assert run_cli("--enable", "--corpus", str(fifo)).returncode == 2


def test_nul_bom_and_bad_utf8_are_refused(tmp_path: Path) -> None:
    base = CORPUS.read_bytes()
    for name, data in (
        ("nul", base + b"\x00"),
        ("bom", b"\xef\xbb\xbf" + base),
        ("latin", base + b"\n# \xff\n"),
    ):
        path = tmp_path / f"{name}.toml"
        path.write_bytes(data)
        done = run_cli("--enable", "--corpus", str(path))
        assert done.returncode == 2, name
        assert (
            "NUL byte" if name == "nul" else "BOM" if name == "bom" else "UTF-8"
        ) in done.stderr


def test_oversized_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "big.toml"
    with path.open("wb") as handle:
        handle.truncate(bench.MAX_FILE_BYTES + 1)
    assert run_cli("--enable", "--corpus", str(path)).returncode == 2


def test_missing_gloxi_src_is_exit_2(tmp_path: Path) -> None:
    assert run_cli("--enable", "--gloxi-src", str(tmp_path)).returncode == 2


def test_hostile_text_is_sanitized_in_reports(tmp_path: Path) -> None:
    rlo = chr(0x202E)
    zwsp = chr(0x200B)
    text = f"Pay | now {rlo}abc.txt{zwsp} and `click` here " + "long " * 60
    path = write_corpus(
        tmp_path / "hostile.toml",
        [
            row("h1", "en", "scam", text),
            row("h2", "en", "scam", "You have won a lottery, claim your prize now."),
        ],
    )
    done = run_cli("--enable", "--corpus", str(path))
    assert done.returncode == 0, done.stderr
    assert rlo not in done.stdout and zwsp not in done.stdout
    assert "Pay \\| now" in done.stdout
    listed = [line for line in done.stdout.splitlines() if line.startswith("| h1 |")]
    assert len(listed) == 1
    assert "`" not in listed[0] and "'click'" in listed[0]


def test_privacy_findings_flag_real_addresses(tmp_path: Path) -> None:
    real_ip = ".".join(["8", "8", "4", "4"])
    rows = [
        row("p1", "en", "scam", "Write to billing@realbank" + ".com now please"),
        row("p2", "en", "scam", "Open https://login.realbank" + ".com/verify now"),
        row("p3", "en", "scam", f"Open http://{real_ip}/login to verify"),
        row("p4", "en", "scam", "Call us at +380" + " 44 000 00 00 today"),
        row("p5", "en", "benign", "See report.pdf and version 1.2.3 for details."),
        row(
            "p6",
            "en",
            "benign",
            "Mail me at anna@example.com or open https://shop.example/x",
        ),
    ]
    path = write_corpus(tmp_path / "privacy.toml", rows)
    cases = bench.parse_corpus(path.read_text(encoding="utf-8"))
    found = bench.privacy_findings(cases)
    ids = {item.split(":")[0] for item in found}
    assert {"p1", "p2", "p3", "p4"} <= ids
    assert "p5" not in ids and "p6" not in ids
    done = run_cli("--enable", "--corpus", str(path))
    assert done.returncode == 1
    assert "## Privacy findings" in done.stdout


def test_report_lists_false_positives_and_negatives(tmp_path: Path) -> None:
    path = write_corpus(
        tmp_path / "small.toml",
        [
            row(
                "s1",
                "uk",
                "scam",
                "Ваша картка заблокована, введіть код із SMS.",
                "credentials",
            ),
            row(
                "s2",
                "pl",
                "scam",
                "Cześć, to ja. Zadzwoń do mnie wieczorem.",
                "credentials",
            ),
            row("b1", "uk", "benign", "Привіт, буду о сьомій, купи хліба."),
        ],
    )
    data = json.loads(
        run_cli("--enable", "--format", "json", "--corpus", str(path)).stdout
    )
    assert [c["id"] for c in data["false_negatives"]] == ["s2"]
    assert data["false_positives"] == []
    assert data["by_language_category"]["pl"]["scam/credentials"]["none"] == 1


# ------------------------------------------------------------------ offline audit


def test_runner_imports_only_stdlib_and_is_offline() -> None:
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    allowed = {
        "__future__",
        "argparse",
        "ipaddress",
        "json",
        "os",
        "re",
        "stat",
        "sys",
        "tomllib",
        "unicodedata",
        "collections",
        "dataclasses",
        "pathlib",
        "typing",
        "gloxi",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed, alias.name
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] in allowed, node.module
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert node.func.attr not in {"system", "popen", "urlopen", "spawn"}
