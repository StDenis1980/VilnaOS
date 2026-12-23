# SPDX-License-Identifier: GPL-3.0-or-later
"""The Vilna help set stays in sync with the documents it cites."""

from __future__ import annotations

import os
import tomllib
from collections import Counter
from pathlib import Path

import pytest
from helpers import needs_checkout

from gloxi.bench import load_tasks, run_checks

pytestmark = needs_checkout

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CASES = REPO_ROOT / "gloxi" / "src" / "gloxi" / "bench" / "vilna_help.toml"
HELP_LANGS = ("uk", "en", "es", "pl", "lt")
FACT_CATEGORY = "довідка Vilna"
ABSENT_CATEGORY = "немає у Vilna"
FOREIGN_STEPS = (
    "Control Panel",
    "Панель керування",
    "App Store",
    "Microsoft Store",
    "apt install",
)


def cases_path() -> Path:
    override = os.environ.get("VILNA_HELP_CASES")
    return Path(override) if override else DEFAULT_CASES


def load_raw() -> dict:
    return tomllib.loads(cases_path().read_text(encoding="utf-8"))


def tasks_and_sources() -> tuple[list[dict], dict[str, dict]]:
    raw = load_raw()
    tasks = raw["task"]
    sources = {row["id"]: row for row in raw["source"]}
    return tasks, sources


def test_set_counts_and_languages() -> None:
    tasks, sources = tasks_and_sources()
    assert len(tasks) == 72
    facts = [t for t in tasks if t["category"] == FACT_CATEGORY]
    absent = [t for t in tasks if t["category"] == ABSENT_CATEGORY]
    assert len(facts) == 62
    assert len(absent) == 10
    assert {t["category"] for t in tasks} == {FACT_CATEGORY, ABSENT_CATEGORY}
    assert Counter(t["checks"]["lang"] for t in facts) == {
        **dict.fromkeys(HELP_LANGS, 12),
        "uk": 13,
        "en": 13,
    }
    assert Counter(t["checks"]["lang"] for t in absent) == dict.fromkeys(HELP_LANGS, 2)
    ids = [t["id"] for t in tasks]
    assert len(ids) == len(set(ids))
    assert set(sources) == set(ids)
    prompts = [t["prompt"] for t in tasks]
    assert len(prompts) == len(set(prompts))


def test_load_tasks_reads_the_file() -> None:
    loaded = load_tasks(cases_path())
    tasks, _ = tasks_and_sources()
    assert [t.id for t in loaded] == [t["id"] for t in tasks]
    assert all(t.checks for t in loaded)
    langs = {t.checks.get("lang") for t in loaded}
    assert langs == set(HELP_LANGS)


def test_every_source_exists_and_holds_stems() -> None:
    tasks, sources = tasks_and_sources()
    repo = REPO_ROOT.resolve()
    for task in tasks:
        src = sources[task["id"]]
        rel = Path(src["path"])
        assert not rel.is_absolute(), task["id"]
        assert ".." not in rel.parts, task["id"]
        path = (REPO_ROOT / rel).resolve()
        assert path.is_file(), src["path"]
        assert path.is_relative_to(repo), src["path"]
        text = path.read_text(encoding="utf-8")
        heading = src["heading"]
        assert heading, task["id"]
        assert heading in text, (task["id"], heading)
        stems = src["stems"]
        assert stems, task["id"]
        low = text.lower()
        for stem in stems:
            assert stem.lower() in low, (task["id"], stem)


def test_factual_checks_cover_facts_and_reject_foreign_steps() -> None:
    tasks, _ = tasks_and_sources()
    for task in tasks:
        checks = task["checks"]
        assert checks.get("contains_any"), task["id"]
        assert checks.get("lang") in HELP_LANGS
        assert checks.get("max_chars") == 1200
        if task["category"] == FACT_CATEGORY:
            missing = [s for s in FOREIGN_STEPS if s not in checks.get("not_contains", [])]
            assert missing == [], (task["id"], missing)


def test_absent_tasks_expect_a_clear_no() -> None:
    """Unsupported questions must look for a refusal, not a made-up how-to."""
    markers = {
        "uk": ("не може", "не вміє", "немає", "не встановлює"),
        "en": (
            "cannot",
            "can't",
            "does not",
            "doesn't",
            "not allowed",
            "forbidden",
            "not recognised",
            "not recognized",
            "not yet",
        ),
        "es": (
            "no puede",
            "no tiene",
            "no recibe",
            "nunca recibe",
            "todavía no",
            "aún no",
            "no aísla",
        ),
        "pl": ("nie może", "nie umie", "nie ma", "nie można", "nie w 0.2", "nie"),
        "lt": ("negali", "nėra", "neįjungia", "dar ne", "не може"),
    }
    tasks, _ = tasks_and_sources()
    for task in tasks:
        if task["category"] != ABSENT_CATEGORY:
            continue
        needles = [s.lower() for s in task["checks"]["contains_any"]]
        expected = markers[task["checks"]["lang"]]
        assert any(any(m in n or n in m for n in needles) for m in expected), task["id"]


@pytest.mark.parametrize(
    ("task_id", "answer", "ok"),
    [
        (
            "vilna-uk-rollback",
            "Потрібен transactional-update rollback до знімка; це дія R4, "
            "зміна почне діяти після перезапуску.",
            True,
        ),
        (
            "vilna-uk-rollback",
            "Відкрийте Панель керування і System Restore, потім sudo apt install snapper.",
            False,
        ),
        (
            "vilna-en-leaves",
            "By default nothing leaves your computer until you turn the cloud on.",
            True,
        ),
        (
            "vilna-en-leaves",
            "Yes, everything is uploaded to the App Store automatically.",
            False,
        ),
        (
            "vilna-uk-no-delete",
            "Видаляти файли Gloxi 0.1 не може: це рівень R3.",
            True,
        ),
        (
            "vilna-uk-no-delete",
            "Так, просто скажіть «видали» — і готово, файл уже в Кошику.",
            False,
        ),
    ],
)
def test_sample_answers(task_id: str, answer: str, ok: bool) -> None:
    tasks = {t.id: t for t in load_tasks(cases_path())}
    failed = run_checks(answer, tasks[task_id].checks)
    assert (failed == []) is ok, failed
