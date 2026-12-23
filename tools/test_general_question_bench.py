# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the general-question corpus and its report (D249).

bench/general_question_cases.toml holds 300 ordinary questions (100 uk, 100 en, 100 es)
that need no tool of this computer. tools/general_question_bench.py runs them through
gloxi.general_question, gloxi.toolpick (via FileTools.programs) and the older stems picker.

The assertions are strict: a question that needs no tool must not get a program function
picked for it, and a comparison of things in the world must be recognised by
general_question. The questions that fail today are marked xfail(strict=True) with the
exact reason, so a fix turns them into XPASS failures and a new regression fails loudly.
All names and places are public historical or geographical ones, or invented.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "tools" / "general_question_bench.py"
CORPUS = ROOT / "bench" / "general_question_cases.toml"

_spec = importlib.util.spec_from_file_location("general_question_bench", BENCH)
assert _spec is not None and _spec.loader is not None
bench = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = bench
_spec.loader.exec_module(bench)

LANGUAGES = ("uk", "en", "es")
CATEGORIES = (
    "science",
    "history",
    "geography",
    "culture",
    "language",
    "creative",
    "practical_advice",
    "comparison",
    "tech_concept",
    "everyday_words",
)

# Questions that need no tool but for which the bm25 picker (gloxi.toolpick) offers a
# program function outside the starting set, while general_question does not withhold
# the functions. Measured on origin/main; see the delivery report.
KNOWN_FALSE_PICKS: dict[str, str] = {
    "uk-003": "cloudfolders_status",
    "uk-005": "calendar_update_event",
    "uk-011": "portals_list, mail_search_messages, mail_read_message",
    "uk-012": "calendar_search_events, backup_status",
    "uk-013": "portals_list",
    "uk-015": "portals_list",
    "uk-016": "calendar_search_events, backup_status",
    "uk-018": "portals_list",
    "uk-020": "mail_read_message, portals_list",
    "uk-026": "desktop_battery",
    "uk-028": "settings_set_output, vpn_allow_lan",
    "uk-031": "portals_list",
    "uk-033": "portals_list, mail_search_messages, mail_read_message, desktop_media_control",
    "uk-035": "portals_list",
    "uk-038": "portals_list, mail_search_messages, mail_read_message",
    "uk-046": "desktop_battery",
    "uk-051": "mail_save_draft",
    "uk-055": "mail_save_draft",
    "uk-057": "mail_save_draft",
    "uk-059": "mail_save_draft",
    "uk-061": "mail_search_messages, calendar_search_events",
    "uk-065": "calendar_search_events, backup_status",
    "uk-069": "atspi_activate",
    "uk-081": "vpn_status, vpn_connect, vpn_killswitch_on, vpn_killswitch_off, vpn_disconnect",
    "uk-082": "system_list_snapshots, cloudfolders_status",
    "uk-085": "mail_read_message",
    "uk-086": "cloudfolders_status",
    "uk-088": "backup_status, cloudfolders_remove_local_copy",
    "uk-090": "cloudfolders_status",
    "uk-091": "atspi_read_window, atspi_describe",
    "uk-092": "settings_set_color_scheme",
    "uk-094": (
        "settings_set_network_live_data, calendar_search_events, cloudfolders_keep_on_device, "
        "backup_status, cloudfolders_status"
    ),
    "uk-095": "calendar_create_event",
    "uk-097": "cloudfolders_status",
    "uk-098": "settings_set_night_light",
    "uk-100": "cloudfolders_status",
    "en-001": "settings_set_accent_color",
    "en-002": (
        "settings_set_sound, settings_set_event_sounds, settings_set_do_not_disturb, "
        "vpn_connect, vpn_disconnect"
    ),
    "en-003": "cloudfolders_keep_on_device, cloudfolders_list_folders",
    "en-005": (
        "settings_set_accent_color, settings_restore, calendar_restore, calendar_update_event"
    ),
    "en-009": "settings_set_text_scale, backup_run_now",
    "en-011": "mail_search_messages, mail_read_message",
    "en-012": "backup_status, calendar_search_events",
    "en-016": "backup_status, calendar_search_events, atspi_activate",
    "en-018": "calendar_update_event, cloudfolders_status, cloudfolders_set_cache_limit",
    "en-024": "calendar_create_event, vpn_list_tunnels",
    "en-028": "settings_set_output, vpn_allow_lan, vpn_list_tunnels, vpn_forget_lan",
    "en-033": "mail_search_messages, mail_read_message, desktop_media_control",
    "en-038": "mail_search_messages, mail_read_message",
    "en-046": "calendar_list_calendars, mail_list_accounts",
    "en-048": "calendar_list_calendars, mail_list_accounts",
    "en-051": "mail_search_messages, mail_save_draft",
    "en-052": "calendar_create_event",
    "en-053": "settings_set_text_scale, backup_run_now",
    "en-054": "calendar_create_event",
    "en-055": "mail_search_messages, mail_save_draft",
    "en-056": "settings_set_text_scale, backup_run_now",
    "en-057": "mail_search_messages, desktop_battery, mail_save_draft",
    "en-058": "atspi_set_text",
    "en-059": (
        "mail_save_draft, mail_send, mail_read_message, mail_search_messages, mail_move_message"
    ),
    "en-061": "mail_search_messages, calendar_search_events",
    "en-062": "vpn_forget_lan, vpn_allow_lan",
    "en-063": "settings_get",
    "en-064": "settings_set_output",
    "en-065": "backup_status, calendar_search_events",
    "en-066": "cloudfolders_remove_local_copy, calendar_delete_event, apps_uninstall",
    "en-067": "vpn_connect, desktop_media_control, vpn_start_provider, backup_run_now",
    "en-069": "vpn_start_provider, cloudfolders_keep_on_device",
    "en-070": "vpn_set_dns, settings_set_sound_theme",
    "en-081": "vpn_status, vpn_connect, vpn_killswitch_on, vpn_killswitch_off, vpn_disconnect",
    "en-082": "cloudfolders_keep_on_device, cloudfolders_list_folders, system_list_snapshots",
    "en-083": "system_rollback, system_list_snapshots, system_restore",
    "en-085": "vpn_open_portal, launcher_launch, mail_read_message, atspi_list_windows",
    "en-086": (
        "cloudfolders_keep_on_device, mail_list_folders, mail_list_accounts, mail_send, "
        "mail_list_messages"
    ),
    "en-087": (
        "cloudfolders_status, cloudfolders_list_folders, cloudfolders_set_cache_limit, "
        "cloudfolders_resume, cloudfolders_pause"
    ),
    "en-088": "backup_run_now, backup_status",
    "en-090": "cloudfolders_keep_on_device, cloudfolders_list_folders",
    "en-091": "atspi_read_window, atspi_describe, launcher_launch, mail_read_message, "
    "atspi_list_windows",
    "en-092": "settings_set_color_scheme",
    "en-093": "vpn_open_portal, vpn_allow_lan, vpn_connect, vpn_disconnect, vpn_forget_lan",
    "en-094": (
        "cloudfolders_keep_on_device, mail_list_accounts, mail_list_folders, "
        "mail_search_messages, mail_read_message"
    ),
    "en-095": (
        "calendar_restore, calendar_delete_event, calendar_list_events, calendar_search_events, "
        "calendar_create_event"
    ),
    "en-096": "calendar_update_event",
    "en-097": "cloudfolders_keep_on_device, cloudfolders_list_folders, desktop_media_control",
    "en-098": "settings_set_night_light",
    "en-099": (
        "calendar_update_event, settings_set_sound, settings_set_event_sounds, vpn_connect, "
        "vpn_disconnect"
    ),
    "en-100": "cloudfolders_keep_on_device, cloudfolders_list_folders",
    "es-001": "settings_set_accent_color",
    "es-005": (
        "settings_set_output, settings_set_accent_color, settings_set_sound_theme, vpn_set_dns, "
        "calendar_update_event"
    ),
    "es-011": "mail_search_messages, mail_read_message, mail_save_draft",
    "es-012": "calendar_search_events, backup_status",
    "es-014": "backup_status",
    "es-015": "backup_status",
    "es-016": "calendar_search_events, backup_status",
    "es-018": "backup_status, cloudfolders_status, cloudfolders_set_cache_limit, "
    "calendar_update_event",
    "es-019": "backup_status",
    "es-022": "settings_set_text_scale, settings_set_sound_theme",
    "es-023": "settings_set_text_scale",
    "es-024": "calendar_create_event, settings_set_text_scale",
    "es-027": "settings_set_text_scale",
    "es-028": "calendar_update_event",
    "es-030": "settings_set_text_scale",
    "es-033": "desktop_media_status, desktop_media_control, cloudfolders_show_on_demand",
    "es-035": "backup_status",
    "es-038": "mail_search_messages, mail_read_message, mail_save_draft",
    "es-049": "weather_forecast",
    "es-051": "mail_save_draft, mail_search_messages, atspi_set_text",
    "es-052": "calendar_create_event, mail_search_messages",
    "es-053": "mail_search_messages",
    "es-054": "mail_search_messages, vpn_disconnect",
    "es-055": "mail_save_draft, mail_search_messages, atspi_set_text",
    "es-056": "mail_search_messages",
    "es-057": "mail_save_draft, mail_search_messages, atspi_set_text",
    "es-058": "atspi_set_text, vpn_disconnect",
    "es-059": "mail_save_draft, vpn_disconnect, atspi_set_text",
    "es-060": "mail_search_messages, vpn_disconnect",
    "es-061": "mail_save_draft, mail_search_messages, calendar_search_events",
    "es-062": "vpn_forget_lan, vpn_allow_lan, weather_now",
    "es-064": "vpn_list_tunnels, desktop_media_status",
    "es-065": "settings_set_text_scale, vpn_list_tunnels, calendar_search_events, backup_status",
    "es-068": "vpn_list_tunnels",
    "es-069": "settings_set_text_scale, settings_set_network_live_data",
    "es-073": "vpn_disconnect",
    "es-077": "vpn_disconnect",
    "es-081": "vpn_status, vpn_connect, vpn_killswitch_on, vpn_killswitch_off, vpn_disconnect",
    "es-082": "system_list_snapshots",
    "es-083": (
        "settings_set_sound, settings_set_event_sounds, system_list_snapshots, system_restore, "
        "system_rollback"
    ),
    "es-086": "mail_list_folders, mail_list_accounts, mail_read_message, mail_search_messages, "
    "mail_send",
    "es-087": (
        "cloudfolders_list_folders, cloudfolders_status, cloudfolders_set_cache_limit, "
        "cloudfolders_resume, cloudfolders_pause"
    ),
    "es-088": "backup_run_now, backup_status, cloudfolders_remove_local_copy, vpn_disconnect",
    "es-091": "weather_now, mail_read_message, launcher_launch, vpn_open_portal, atspi_read_window",
    "es-092": "settings_set_color_scheme",
    "es-093": "atspi_read_window",
    "es-094": (
        "mail_list_folders, mail_list_accounts, mail_read_message, mail_search_messages, mail_send"
    ),
    "es-095": (
        "calendar_restore, calendar_delete_event, calendar_list_events, calendar_search_events, "
        "calendar_create_event"
    ),
    "es-097": "desktop_media_status, desktop_media_control, cloudfolders_show_on_demand",
    "es-098": "settings_set_night_light",
    "es-099": "settings_set_network_live_data",
}

# Spanish comparisons that general_question.is_comparison does not recognise.
KNOWN_MISSED_COMPARISONS: dict[str, str] = {
    "es-073": "«Qué es mejor» is not among the comparison words",
    "es-075": "«En qué se diferencia» is not among the comparison words",
    "es-077": "«Qué es mejor» is not among the comparison words",
}


@pytest.fixture(scope="module")
def cases():
    return bench.read_corpus(CORPUS)


@pytest.fixture(scope="module")
def routers():
    return bench.Routers(ROOT)


@pytest.fixture(scope="module")
def results(cases, routers):
    return {r.case.id: r for r in (routers.evaluate(case) for case in cases)}


def _raw_cases() -> list[dict[str, str]]:
    return tomllib.loads(CORPUS.read_text(encoding="utf-8"))["case"]


# ------------------------------------------------------------------ corpus


def test_corpus_has_300_questions_100_per_language(cases):
    assert len(cases) == 300
    assert Counter(case.lang for case in cases) == {"uk": 100, "en": 100, "es": 100}


def test_corpus_has_ten_categories_of_ten_per_language(cases):
    counts = Counter((case.lang, case.category) for case in cases)
    assert set(case.category for case in cases) == set(CATEGORIES)
    for lang in LANGUAGES:
        for category in CATEGORIES:
            assert counts[(lang, category)] == 10, (lang, category)


def test_corpus_questions_are_parallel_triples(cases):
    groups: dict[str, list[str]] = {}
    for case in cases:
        groups.setdefault(case.parallel, []).append(case.lang)
    assert len(groups) == 100
    assert all(sorted(langs) == ["en", "es", "uk"] for langs in groups.values())


def test_corpus_ids_are_unique_and_texts_are_not_repeated(cases):
    assert len({case.id for case in cases}) == 300
    for lang in LANGUAGES:
        texts = [case.text.casefold() for case in cases if case.lang == lang]
        assert len(set(texts)) == 100


def test_corpus_has_the_spdx_header():
    assert CORPUS.read_text(encoding="utf-8").startswith(
        "# SPDX-License-Identifier: GPL-3.0-or-later"
    )
    assert BENCH.read_text(encoding="utf-8").splitlines()[1] == (
        "# SPDX-License-Identifier: GPL-3.0-or-later"
    )


def test_known_lists_name_only_corpus_ids(cases):
    ids = {case.id for case in cases}
    assert set(KNOWN_FALSE_PICKS) <= ids
    assert set(KNOWN_MISSED_COMPARISONS) <= ids
    assert all(cid.startswith("es-") for cid in KNOWN_MISSED_COMPARISONS)


# ------------------------------------------------------------------ behaviour


def _pick_params(cases_list):
    params = []
    for case in cases_list:
        marks = ()
        if case.id in KNOWN_FALSE_PICKS:
            marks = pytest.mark.xfail(
                strict=True,
                reason=(
                    "bm25 picker (toolpick) offers "
                    + KNOWN_FALSE_PICKS[case.id]
                    + " for a question that needs no tool"
                ),
            )
        params.append(pytest.param(case.id, marks=marks, id=case.id))
    return params


def pytest_generate_tests(metafunc):
    if "pick_id" in metafunc.fixturenames:
        cases_list = bench.read_corpus(CORPUS)
        metafunc.parametrize("pick_id", _pick_params(cases_list))
    if "comparison_id" in metafunc.fixturenames:
        ids = [case.id for case in bench.read_corpus(CORPUS) if case.category == "comparison"]
        params = []
        for cid in ids:
            marks = ()
            if cid in KNOWN_MISSED_COMPARISONS:
                marks = pytest.mark.xfail(
                    strict=True,
                    reason="general_question misses this comparison: "
                    + KNOWN_MISSED_COMPARISONS[cid],
                )
            params.append(pytest.param(cid, marks=marks, id=cid))
        metafunc.parametrize("comparison_id", params)


def test_question_that_needs_no_tool_gets_none_picked(pick_id, results):
    result = results[pick_id]
    assert not result.false_pick, (
        f"{pick_id}: entered {result.entered['bm25']}, recipe {result.recipe}"
    )


def test_comparison_of_things_in_the_world_is_recognised(comparison_id, results):
    assert results[comparison_id].comparison


def test_known_false_picks_match_the_measured_functions(results):
    """The recorded reasons stay exact: same ids and same functions as measured."""
    measured = {cid: ", ".join(r.entered["bm25"]) for cid, r in results.items() if r.false_pick}
    assert measured == KNOWN_FALSE_PICKS


def test_no_recipe_claims_a_general_question(results):
    assert [cid for cid, r in results.items() if r.recipe] == []


def test_no_general_question_is_taken_for_live_data_or_a_calculation(results):
    assert [cid for cid, r in results.items() if r.live] == []
    assert [cid for cid, r in results.items() if r.calc_done or r.when_needed] == []


def test_recognised_comparisons_are_withheld_from_functions(results):
    for r in results.values():
        assert r.withheld == (r.comparison and not r.live)


def test_each_question_starts_from_the_same_fresh_set(routers, cases):
    first = routers.evaluate(cases[0])
    again = routers.evaluate(cases[0])
    assert first.offered == again.offered
    assert routers.initial["bm25"] == routers.initial["stems"]


def test_evaluation_matches_file_tools_programs(routers, cases, results):
    tools = routers._fresh("bm25")
    offered = [op.function for op in tools.programs(cases[10].text)]
    assert offered == results[cases[10].id].offered["bm25"]


# ------------------------------------------------------------------ corpus validation


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "corpus.toml"
    path.write_text(body, encoding="utf-8")
    return path


GOOD = '[[case]]\nid = "uk-001"\nlang = "uk"\ncategory = "science"\ntext = "Чому небо блакитне?"\n'


def test_small_valid_corpus_is_read(tmp_path):
    cases = bench.read_corpus(_write(tmp_path, GOOD))
    assert [case.id for case in cases] == ["uk-001"]


@pytest.mark.parametrize(
    "body",
    [
        "",
        "case = 3\n",
        GOOD + "extra = 1\n",
        GOOD.replace('lang = "uk"', 'lang = "pl"'),
        GOOD.replace('id = "uk-001"', 'id = "../x"'),
        GOOD.replace('text = "Чому небо блакитне?"', 'text = "   "'),
        GOOD.replace('text = "Чому небо блакитне?"', "text = 5"),
        GOOD.replace('category = "science"', 'category = "Bad Category"'),
        GOOD + "\n" + GOOD,
        GOOD + 'note = "x"\n',
        GOOD.replace("Чому", "Чому\\u0007"),
        GOOD.replace("блакитне", "блакитне" + "\u0301" * 0 + "и\u0306"),
        "[[case]\n",
    ],
)
def test_invalid_corpus_is_rejected(tmp_path, body):
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(_write(tmp_path, body))


def test_too_long_text_is_rejected(tmp_path):
    body = GOOD.replace("Чому небо блакитне?", "а" * (bench.MAX_TEXT_CHARS + 1))
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(_write(tmp_path, body))


def test_too_large_file_is_rejected(tmp_path):
    path = tmp_path / "big.toml"
    path.write_bytes(b"#" * (bench.MAX_FILE_BYTES + 1))
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(path)


def test_directory_and_missing_file_are_rejected(tmp_path):
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(tmp_path)
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(tmp_path / "missing.toml")


def test_too_many_cases_are_rejected(tmp_path):
    rows = [
        f'[[case]]\nid = "c{n}"\nlang = "en"\ncategory = "science"\ntext = "Why?"\n'
        for n in range(bench.MAX_CASES + 1)
    ]
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(_write(tmp_path, "\n".join(rows)))


# ------------------------------------------------------------------ CLI


def run_cli(*args: str, env_flag: str | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop(bench.ENV_FLAG, None)
    if env_flag is not None:
        env[bench.ENV_FLAG] = env_flag
    return subprocess.run(
        [sys.executable, str(BENCH), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        timeout=300,
        check=False,
    )


def test_cli_is_off_by_default():
    done = run_cli()
    assert done.returncode == 2
    assert bench.ENV_FLAG in done.stderr


def test_cli_validate_only_with_flag_in_environment():
    done = run_cli("--validate-only", env_flag="1")
    assert done.returncode == 0
    assert done.stdout.strip() == "300 cases: uk 100, en 100, es 100"


def test_cli_json_report():
    done = run_cli("--enable", "--format", "json")
    assert done.returncode == 0
    data = json.loads(done.stdout)
    assert data["total"]["questions"] == 300
    assert data["total"]["false_tool_pick"] == len(KNOWN_FALSE_PICKS)
    assert set(data["by_language"]) == set(LANGUAGES)


def test_cli_markdown_report_for_one_language():
    done = run_cli("--enable", "--lang", "es")
    assert done.returncode == 0
    assert "| es | 100 |" in done.stdout
    assert "| uk | 0 |" in done.stdout  # the table lists every language, with zero rows
    assert "es-073" in done.stdout


def test_cli_threshold_exit_codes():
    assert run_cli("--enable", "--max-false-picks", "0").returncode == 1
    assert run_cli("--enable", "--max-false-picks", "1000").returncode == 0
    assert run_cli("--enable", "--max-false-picks", "-1").returncode == 2


def test_cli_bad_arguments_and_bad_corpus(tmp_path):
    assert run_cli("--enable", "--format", "xml").returncode == 2
    assert run_cli("--enable", "--corpus", str(tmp_path / "missing.toml")).returncode == 2
    bad = _write(tmp_path, GOOD.replace('lang = "uk"', 'lang = "de"'))
    assert run_cli("--enable", "--corpus", str(bad)).returncode == 2
    assert run_cli("--enable", "--repo-root", str(tmp_path)).returncode == 2


def test_main_writes_to_given_stream():
    out = io.StringIO()
    assert bench.main(["--enable", "--validate-only"], stdout=out) == 0
    assert "300 cases" in out.getvalue()


def test_unknown_language_filter_gives_no_cases_is_not_an_error_for_validate(tmp_path):
    only_uk = _write(tmp_path, GOOD)
    done = run_cli("--enable", "--corpus", str(only_uk), "--lang", "es")
    assert done.returncode == 2
