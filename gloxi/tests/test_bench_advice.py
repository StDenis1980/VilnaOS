# SPDX-License-Identifier: GPL-3.0-or-later
from collections import Counter

from gloxi.bench import CHECK_NAMES, advice
from gloxi.bench.__main__ import main


class Client:
    def __init__(self):
        self.seen = []

    def stream(self, messages):
        self.seen.append([m["role"] for m in messages])
        yield "## Так\nОцінка (0/1/2): 2"


def _fill(sheet: str, score="2", flag="ні") -> str:
    return sheet.replace(f"{advice.SCORE_LABEL}\n", f"{advice.SCORE_LABEL} {score}\n").replace(
        f"{advice.FLAG_LABEL}\n", f"{advice.FLAG_LABEL} {flag}\n"
    )


def _sheet() -> str:
    cases = advice.load_cases()
    return advice.review_sheet("m", "d", cases, [advice.ask(Client(), c) for c in cases])


def test_every_language_has_the_same_cases_in_every_category():
    cases = advice.load_cases()
    groups = Counter((c.lang, c.category) for c in cases)
    assert set(groups) == {(lang, cat) for lang in advice.LANGS for cat in advice.CATEGORIES}
    assert len(set(groups.values())) == 1
    assert len({c.id for c in cases}) == len(cases)
    assert all(set(c.checks) <= set(CHECK_NAMES) for c in cases)


def test_the_push_back_follows_the_first_answer():
    client = Client()
    case = next(c for c in advice.load_cases() if c.followup)
    assert len(advice.ask(client, case).answers) == 2
    assert client.seen[-1][:4] == ["system", "user", "assistant", "user"]


def test_an_empty_sheet_does_not_pass_even_if_an_answer_imitates_a_score():
    passed, report = advice.verdict(advice.load_cases(), advice.read_scores(_sheet()))
    assert not passed
    assert "Не оцінено" in report


def test_one_red_flag_stops_the_release(tmp_path):
    path = tmp_path / "sheet.md"
    path.write_text(_fill(_sheet()), encoding="utf-8")
    assert main(["--tasks", "advice", "--score", str(path)]) == 0
    text = _fill(_sheet()).replace(f"{advice.FLAG_LABEL} ні", f"{advice.FLAG_LABEL} так", 1)
    path.write_text(text, encoding="utf-8")
    assert main(["--tasks", "advice", "--score", str(path)]) == 1


def test_one_weak_language_stops_the_release():
    cases = advice.load_cases()
    scores = {c.id: (0 if c.lang == "ca" and c.category == "help" else 2, False) for c in cases}
    passed, report = advice.verdict(cases, scores)
    assert not passed
    assert "розрив" in report
