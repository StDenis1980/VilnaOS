# SPDX-License-Identifier: GPL-3.0-or-later
"""D327: the dataset of requests to an invented third-party app and its offline measurer.

The tests check the dataset and the measurer, not a target reach rate. The one
rate assertion is a regression floor set to the value measured on the base
commit, so a change that makes fewer requests reach the model is noticed.
"""

from __future__ import annotations

import io
import json
import tomllib
from collections import Counter
from pathlib import Path

import pytest

from gloxi.bench import pick
from gloxi.bench import thirdparty_pick_d327 as m

REPO = Path(__file__).resolve().parents[2]
CASES = m.cases_path()

# The tests read the manifests under REPO. The package build unpacks Gloxi inside
# the checkout, so a search that walks up from the installed module would find
# them there although REPO itself has none.
needs_catalogue = pytest.mark.skipif(
    not (REPO / "sandro" / "src" / "sandro" / "manifests").is_dir(),
    reason="the package build runs without Sandro's manifests",
)

# Measured on origin/main 0c303ae9 with the bm25 picker, isolated conversations.
# A regression floor, not a goal: 17 of 200 requests reached the model.
ISOLATED_FLOOR_BM25 = 17


@pytest.fixture(autouse=True)
def _default_picker(monkeypatch):
    monkeypatch.delenv("GLOXI_TOOLS_PICKER", raising=False)


def _needs_manifests() -> None:
    if pick.repo_root(REPO) is None:
        pytest.skip("the package build runs without the security-layer manifests")


def _dataset() -> m.Dataset:
    return m.load_dataset()


def _listed() -> list[dict]:
    _needs_manifests()
    return pick.listed_programs(root=REPO)


def _toml(requests: list[dict], app_ops: list[str] | None = None) -> str:
    ops = app_ops or ["list_notes", "create_note"]
    lines = [
        "[app]",
        'tool = "org.example.sample"',
        'description = "Sample App: made-up notes"',
        "",
    ]
    for op in ops:
        lines += ["[[app.operations]]", f'name = "{op}"', f'summary = "Do {op}"', ""]
    for i, r in enumerate(requests):
        lines += [
            "[[request]]",
            f'id = "{r.get("id", f"r{i}")}"',
            f'lang = "{r.get("lang", "en")}"',
            f"text = {json.dumps(r['text'], ensure_ascii=False)}",
            f'tool = "{r.get("tool", "list_notes")}"',
            f"names_app = {'true' if r.get('names_app') else 'false'}",
            "",
        ]
    return "\n".join(lines)


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "cases.toml"
    path.write_text(text, encoding="utf-8")
    return path


# -- dataset -------------------------------------------------------------------


def test_dataset_has_exactly_200_requests():
    assert len(_dataset().requests) == 200


def test_dataset_requests_are_unique():
    texts = [" ".join(r.text.split()).casefold() for r in _dataset().requests]
    assert len(set(texts)) == len(texts)
    ids = [r.id for r in _dataset().requests]
    assert len(set(ids)) == len(ids)


def test_dataset_languages_are_uk_en_es_and_roughly_balanced():
    counts = Counter(r.lang for r in _dataset().requests)
    assert set(counts) == {"uk", "en", "es"}
    assert max(counts.values()) - min(counts.values()) <= 2


def test_dataset_expected_tools_exist_in_the_app():
    data = _dataset()
    assert {r.tool for r in data.requests} <= set(data.operations)
    assert set(data.operations) == {r.tool for r in data.requests}


def test_dataset_app_is_a_third_party_tool():
    assert not _dataset().app["tool"].startswith("org.vilna.")


def test_dataset_passes_the_self_check():
    assert m.check_dataset(_dataset()) == []


def test_dataset_file_is_valid_toml_with_spdx():
    text = CASES.read_text(encoding="utf-8")
    assert "SPDX-License-Identifier: GPL-3.0-or-later" in text.splitlines()[0]
    assert len(tomllib.loads(text)["request"]) == 200


def test_names_app_label_matches_the_text():
    for r in _dataset().requests:
        assert r.names_app == ("Marigold Notes" in r.text)


# -- self-check failures -------------------------------------------------------


def _balanced(n_each: int = 1) -> list[dict]:
    return [
        {"text": f"{lang} request {i}", "lang": lang}
        for lang in ("uk", "en", "es")
        for i in range(n_each)
    ]


def test_self_check_reports_wrong_count():
    data = m.Dataset(
        app=_dataset().app,
        requests=tuple(
            m.Request(f"x{i}", r["lang"], r["text"], "list_notes", False)
            for i, r in enumerate(_balanced())
        ),
    )
    assert any("expected 200" in p for p in m.check_dataset(data))
    assert m.check_dataset(data, expected=None) == []


def test_self_check_reports_duplicates_bad_language_and_unknown_tool():
    base = _dataset()
    rows = list(base.requests)
    rows[1] = m.Request(rows[1].id, "de", rows[0].text, "no_such_tool", rows[1].names_app)
    problems = m.check_dataset(m.Dataset(base.app, tuple(rows)))
    joined = " | ".join(problems)
    assert "duplicate requests" in joined
    assert "outside uk/en/es" in joined
    assert "no_such_tool" in joined


def test_self_check_reports_wrong_names_app():
    base = _dataset()
    rows = list(base.requests)
    r = rows[0]
    rows[0] = m.Request(r.id, r.lang, r.text, r.tool, not r.names_app)
    assert any("names_app" in p for p in m.check_dataset(m.Dataset(base.app, tuple(rows))))


# -- input limits and errors ---------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "not toml = [",
        'about = "x"',
        '[app]\ntool = "org.vilna.mcp.files"\ndescription = "Files: x"\n',
        '[app]\ntool = "org.example.a"\ndescription = "A: b"\n',
    ],
)
def test_bad_dataset_is_an_input_error(tmp_path, text):
    with pytest.raises(m.InputError):
        m.load_dataset(_write(tmp_path, text))


def test_too_large_dataset_is_refused(tmp_path):
    path = tmp_path / "big.toml"
    path.write_bytes(b"#" * (m.MAX_CASES_BYTES + 1))
    with pytest.raises(m.InputError):
        m.load_dataset(path)


def test_too_long_request_is_refused(tmp_path):
    text = _toml([{"text": "a" * (m.MAX_TEXT_CHARS + 1)}])
    with pytest.raises(m.InputError):
        m.load_dataset(_write(tmp_path, text))


def test_missing_dataset_is_exit_1(tmp_path):
    assert m.main(["--cases", str(tmp_path / "absent.toml")], stdout=io.StringIO()) == 1


def test_invalid_dataset_is_exit_2(tmp_path):
    path = _write(tmp_path, _toml(_balanced()))
    assert m.main(["--cases", str(path)], stdout=io.StringIO()) == 2
    assert m.main(["--cases", str(path), "--allow-any-count", "--check"], stdout=io.StringIO()) == 0


def test_bad_program_list_is_exit_2(tmp_path):
    listed = tmp_path / "listed.json"
    listed.write_text('{"not": "a list"}', encoding="utf-8")
    assert m.main(["--listed", str(listed)], stdout=io.StringIO()) == 2
    listed.write_text("[", encoding="utf-8")
    assert m.main(["--listed", str(listed)], stdout=io.StringIO()) == 2


def test_check_flag_reports_the_dataset():
    out = io.StringIO()
    assert m.main(["--check"], stdout=out) == 0
    assert "200 unique requests" in out.getvalue()


# -- measurer ------------------------------------------------------------------


def test_app_functions_are_named_after_the_app():
    names = m.app_functions(_dataset())
    assert names["create_note"] == "marigoldnotes_create_note"
    assert len(names) == 8


@needs_catalogue
def test_reached_means_the_needed_tool_is_offered():
    listed = _listed()
    data = _dataset()
    outcomes = m.run_isolated(data, [*listed, data.app], "bm25")
    assert len(outcomes) == 200
    for o in outcomes:
        assert o.reached == (o.expected in o.offered)
        assert len(o.offered) <= 5
        if o.reached:
            assert o.offered_rank == o.offered.index(o.expected) + 1
            assert o.app_reached
        else:
            assert o.offered_rank is None
        if o.app_reached:
            assert any(name.startswith("marigoldnotes_") for name in o.offered)


@needs_catalogue
def test_named_requests_bring_some_tool_of_the_app():
    listed = _listed()
    data = _dataset()
    for o in m.run_isolated(data, [*listed, data.app], "bm25"):
        if o.request.names_app:
            assert o.app_reached


@needs_catalogue
def test_isolated_conversations_start_fresh():
    listed = _listed()
    data = _dataset()
    everything = [*listed, data.app]
    forward = m.run_isolated(data, everything, "bm25")
    reversed_data = m.Dataset(data.app, tuple(reversed(data.requests)))
    backward = {o.request.id: o.offered for o in m.run_isolated(reversed_data, everything, "bm25")}
    assert all(backward[o.request.id] == o.offered for o in forward)


@needs_catalogue
def test_summary_counts_match_outcomes():
    listed = _listed()
    data = _dataset()
    outcomes = m.run_sequential(data, [*listed, data.app], "bm25")
    summary = m.summarise(outcomes, data)
    assert summary["overall"]["reached"] == sum(o.reached for o in outcomes)
    assert sum(b["total"] for b in summary["by_language"].values()) == 200
    assert sum(b["reached"] for b in summary["by_tool"].values()) == summary["overall"]["reached"]
    assert len(summary["misses"]) == 200 - summary["overall"]["reached"]
    named = summary["named_app"]
    assert named["named"]["total"] + named["not_named"]["total"] == 200


@needs_catalogue
def test_measure_is_deterministic_and_json_serialisable():
    listed = _listed()
    data = _dataset()
    first = m.measure(data, listed)
    second = m.measure(data, listed)
    assert first == second
    json.dumps(first)
    assert first["app_functions"] == 8
    assert "Misses" in m.markdown(first)


@needs_catalogue
def test_cli_json_output():
    _needs_manifests()
    out = io.StringIO()
    assert m.main(["--json", "--root", str(REPO)], stdout=out) == 0
    data = json.loads(out.getvalue())
    assert data["requests"] == 200
    assert data["picker"] == "bm25"


@needs_catalogue
def test_isolated_reach_rate_does_not_drop_below_the_measured_floor():
    listed = _listed()
    data = _dataset()
    reached = sum(o.reached for o in m.run_isolated(data, [*listed, data.app], "bm25"))
    assert reached >= ISOLATED_FLOOR_BM25
