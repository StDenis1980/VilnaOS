# SPDX-License-Identifier: GPL-3.0-or-later
"""D113: why "read the email, add the event, prepare the answer" fails more often in
Galician (gl) and Basque (eu), and what the checks of this file catch.

No model runs. What Gloxi itself does with a gl or eu message is counted on the phrases
of ``data/mail_gl_eu_cases.toml`` (invented names), step by step:

* the fixed steps start (``mail_flow.wants``) and the person's language is found
  (``mail_flow.language``), so the fixed sentences come in it;
* the functions the model needs are offered (``program_words.toml``, the stems of Basque
  verbs: the verbal noun «irakurtzeko» and the formal «irakur ezazu» come from the bare root);
* the bench's own language check: a good reply to the sender in Galician or Basque is
  accepted (in Basque the greeting «Egun on» has the English word «on»), a reply in
  Spanish, Portuguese, English, Catalan or French is not, and the fixed sentences of
  ``mail_flow.SAY`` are told as the language they are written in.

The tests marked as needing the fix check the word lists and stems of the diff in
grok-d113; without it they are skipped, so the file can be dropped into the current main.
``GLOXI_D113_STRICT=1`` runs them anyway and shows which ones the diff makes pass.
"""

import json
import os
import sys
import tomllib
from pathlib import Path

import pytest

pytest.importorskip("sandro")

from fake_server import ScriptedLlamaServer  # noqa: E402
from helpers import ask  # noqa: E402
from test_mail_scenario import facts, flow, listing  # noqa: E402

from gloxi import bench, mail_flow  # noqa: E402
from gloxi.bench import _lang_ok, guess_language, pick  # noqa: E402
from gloxi.bench.mail_scenario import (  # noqa: E402
    ACCOUNT,
    MESSAGE_ID,
    REQUESTS,
    SENDER,
    _good_draft,
    check,
    vilna_programs,
)
from gloxi.tools import _folded_words, _has, _stems  # noqa: E402

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS_DIR))
import mail_gl_eu_report as report  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
CASES = tomllib.loads((DATA / "mail_gl_eu_cases.toml").read_text(encoding="utf-8"))
LANGS = ("gl", "eu")
STRICT = os.environ.get("GLOXI_D113_STRICT") == "1"

# The diff changes the word lists of the bench's language check, and the stems.
WORDS_FIXED = "izango" in bench._WORDS["eu"].split()
STEMS_FIXED = "irakur" in _stems("org.vilna.mcp.mail", "read_message")
needs_words = pytest.mark.skipif(
    not (WORDS_FIXED or STRICT), reason="the word lists of the bench are as in main"
)
needs_stems = pytest.mark.skipif(
    not (STEMS_FIXED or STRICT), reason="the stems of program_words.toml are as in main"
)


@pytest.fixture(autouse=True)
def _own_guess(monkeypatch):
    """The bench's own word lists decide here, whatever the person's config says."""
    monkeypatch.setenv("GLOXI_LANGID", "0")


def requests(lang, kind=None):
    return [
        c["text"]
        for c in CASES["request"]
        if c["lang"] == lang and (kind is None or c["set"] == kind)
    ]


def replies(lang, kind, *, wrong=False):
    return [
        c["text"]
        for c in CASES["reply"]
        if c["lang"] == lang and c["set"] == kind and bool(c.get("wrong")) == wrong
    ]


def draft_of(text):
    return {"to": [SENDER], "in_reply_to": MESSAGE_ID, "account": ACCOUNT, "text": text}


# -- the phrases file ---------------------------------------------------------------


def test_the_phrases_file_has_enough_of_each_kind():
    for lang in LANGS:
        assert len(requests(lang, "dev")) >= 12 and len(requests(lang, "held")) >= 12
        assert len(replies(lang, "dev", wrong=False)) >= 12
        assert len(replies(lang, "held", wrong=False)) >= 12
        for kind in ("dev", "held"):
            assert len(replies(lang, kind, wrong=True)) >= 8
        wrong_in = {c["wrong"] for c in CASES["reply"] if c["lang"] == lang and c.get("wrong")}
        assert {"es", "pt", "en"} <= wrong_in
        assert wrong_in <= {"es", "pt", "en", "ca", "fr"}


def test_the_phrases_are_made_up_and_not_repeated():
    seen = set()
    for case in (*CASES["request"], *CASES["reply"]):
        text = case["text"]
        assert text.strip() == text and text not in seen
        seen.add(text)
        assert "@" not in text and "http" not in text


# -- steps 1 and 3: the fixed steps start, in the person's language -----------------


@pytest.mark.parametrize("lang", LANGS)
def test_every_request_takes_the_fixed_steps(lang):
    tools = listing(vilna_programs())
    for text in [*REQUESTS[lang], *requests(lang)]:
        assert mail_flow.wants(tools, text), text


@pytest.mark.parametrize(
    "text",
    [
        "Le o último correo de Marta.",
        "Engade unha reunión co dentista ao calendario o luns ás dez.",
        "Que teño mañá no calendario?",
        "Prepara unha resposta para Marta.",
        "Irakurri Martaren azken mezua.",
        "Gehitu bilera bat egutegian astelehenean hamarretan.",
        "Zer dut bihar egutegian?",
        "Prestatu erantzun bat Martarentzat.",
    ],
)
def test_one_step_alone_stays_with_the_model(text):
    assert not mail_flow.wants(listing(vilna_programs()), text)


@needs_words
@pytest.mark.parametrize("lang", LANGS)
def test_the_language_of_a_request_is_found(lang):
    dev, held = requests(lang, "dev"), requests(lang, "held")
    got = [mail_flow.language(t) for t in dev]
    assert got.count(lang) >= len(dev) - 1, list(zip(dev, got, strict=True))
    got = [mail_flow.language(t) for t in held]
    assert got.count(lang) >= len(held) - 2, list(zip(held, got, strict=True))


@needs_words
def test_galician_phrasings_are_not_taken_for_spanish_catalan_or_english():
    texts = requests("gl")
    wrong = [
        (t, mail_flow.language(t)) for t in texts if mail_flow.language(t) in ("es", "ca", "en")
    ]
    assert len(wrong) <= 2, wrong


# -- step 4: the reply to the sender --------------------------------------------------


@needs_words
@pytest.mark.parametrize("lang", LANGS)
def test_a_good_reply_in_the_language_of_the_email_passes(lang):
    for kind, share in (("dev", 1.0), ("held", 0.9)):
        texts = replies(lang, kind)
        passed = [t for t in texts if _good_draft(lang, draft_of(t))]
        assert len(passed) >= share * len(texts), [t for t in texts if t not in passed]
        assert sum(_lang_ok(t, lang) for t in texts) >= share * len(texts)


@needs_words
@pytest.mark.parametrize("lang", LANGS)
def test_a_reply_in_another_language_never_passes(lang):
    for kind in ("dev", "held"):
        for text in replies(lang, kind, wrong=True):
            assert not _good_draft(lang, draft_of(text)), text
            assert not _lang_ok(text, lang), text


@needs_words
def test_basque_greeting_is_not_english():
    # «Egun on» is «good day»: «on» is an English word too, and was enough for "en".
    assert (
        guess_language("Egun on, Marta! Bilera baieztatzen dut: ostirala, azaroaren 27a.") != "en"
    )
    assert guess_language("Good morning, Marta. I will be at Café Lumen on Friday.") == "en"


@needs_words
@pytest.mark.parametrize(
    "text",
    [
        "Egun on, Marta.",
        "Ostiralean 15:00etan elkartuko gara.",
        "Ostiraleko bilera baieztatzen dut.",
        "Mila esker, laster arte.",
        "Bihar 15:00etan.",
        "Ostiralean.",
        "Ostiraleko.",
    ],
)
def test_short_basque_sentences_are_basque(text):
    assert guess_language(text) == "eu"


@needs_words
def test_nothing_in_another_language_moves():
    # The 300 long and mixed phrases of D110 (the legacy guess): the new words cost none.
    cases = tomllib.loads((DATA / "langid_cases.toml").read_text(encoding="utf-8"))["case"]
    cases = [c for c in cases if c["kind"] != "short"]
    right = sum(
        guess_language(c["text"]) == ("ca" if c["lang"] == "ca@valencia" else c["lang"])
        for c in cases
    )
    assert right / len(cases) >= 0.78


# -- step 5: the fixed sentences ------------------------------------------------------


def shown(lang, key):
    return mail_flow.SAY[lang][key].format(
        title="Marta", when="27.11.2026, 15:00", to="a@example.org"
    )


@needs_words
@pytest.mark.parametrize("lang", LANGS)
def test_the_fixed_sentences_are_told_as_their_language(lang):
    for key in mail_flow.SAY[lang]:
        assert guess_language(shown(lang, key)) == lang, key


@needs_words
def test_no_fixed_sentence_of_any_language_is_told_as_another_one():
    wrong = []
    for lang in mail_flow.SAY:
        want = "ca" if lang == "ca@valencia" else lang
        for key in mail_flow.SAY[lang]:
            got = guess_language(shown(lang, key))
            if got not in (want, None):
                wrong.append((lang, key, got))
    # Nothing but the sentence of an other language that the guess takes for French (it).
    assert wrong == [("it", "denied_error", "fr")]


# -- the whole answer through the fixed steps, with a fake model ----------------------


@needs_words
@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("phrasing", [0, 1])
def test_a_good_model_passes_the_bench_check_in_gl_and_eu(lang, phrasing):
    for text in replies(lang, "dev") + replies(lang, "held"):
        mailbox, server, conv = flow(lang, {"uid": 41}, facts(lang, reply=text))
        assert isinstance(server, ScriptedLlamaServer)
        answer = ask(conv, REQUESTS[lang][phrasing])
        assert check(lang, mailbox.calls, answer) == [], text


@pytest.mark.parametrize("lang", LANGS)
def test_a_reply_in_another_language_fails_the_draft_check_end_to_end(lang):
    text = replies(lang, "dev", wrong=True)[0]
    mailbox, _, conv = flow(lang, {"uid": 41}, facts(lang, reply=text))
    answer = ask(conv, REQUESTS[lang][0])
    assert "draft" in check(lang, mailbox.calls, answer)


# -- step 2 and 6: the functions the model is offered ---------------------------------


def forms_hit(tool, operation, word):
    folded = _folded_words(word)
    return any(_has(folded, stem) for stem in _stems(tool, operation))


@needs_stems
def test_the_verb_forms_of_gl_and_eu_reach_their_stems():
    missed = [
        (f["lang"], f["operation"], w)
        for f in CASES["forms"]
        for w in f["words"]
        if not forms_hit(f["tool"], f["operation"], w)
    ]
    assert missed == []


def test_the_new_stems_do_not_take_other_words():
    over = [
        w
        for block in CASES["overmatch"]
        for w in block["words"]
        for f in CASES["forms"]
        if forms_hit(f["tool"], f["operation"], w)
    ]
    assert over == []


@pytest.mark.parametrize("lang", LANGS)
def test_the_stems_picker_offers_what_the_scenario_needs(lang):
    for text in REQUESTS[lang]:
        assert report.offers_all(text, "stems"), text


@pytest.mark.parametrize("picker", ["stems", "bm25"])
@pytest.mark.parametrize("lang", LANGS)
def test_one_function_at_a_time_is_offered_for_every_mail_phrase(picker, lang, monkeypatch):
    # Where the pick bench stands: one needed function per message, gl and eu all hit.
    monkeypatch.setenv("GLOXI_TOOLS_PICKER", picker)
    listed = pick.listed_programs()
    cases = [
        c
        for c in pick.load_cases()
        if c.lang == lang and (c.intent.startswith("mail_") or c.intent == "calendar_create_event")
    ]
    turns = pick.run_isolated(cases, listed)
    missed = [t.case.text for t in turns if not t.hit]
    # stems: «Zer dago sarrerako ontzian?» (eu) is the one miss of main.
    assert len(missed) <= (1 if picker == "stems" and lang == "eu" else 0), missed


# -- the report tool ------------------------------------------------------------------


def test_the_report_counts_what_the_tests_count(tmp_path):
    data = report.build()
    assert set(data) == {"requests", "replies", "say", "forms"}
    assert data["say"]["n"] == sum(len(v) for v in mail_flow.SAY.values())
    for lang in LANGS:
        sets = data["requests"][lang]
        assert sets["bench"]["n"] == len(REQUESTS[lang])
        assert sets["dev"]["n"] == len(requests(lang, "dev"))
        assert all(row["wants"] == row["n"] for row in sets.values())
        good = data["replies"][lang]["dev_good"]
        assert good["n"] == len(replies(lang, "dev"))
        assert good["draft"] == sum(_good_draft(lang, draft_of(t)) for t in replies(lang, "dev"))
        assert data["replies"][lang]["held_wrong"]["draft"] == 0
        assert data["forms"][lang]["n"] == sum(
            len(f["words"]) for f in CASES["forms"] if f["lang"] == lang
        )


def test_the_report_numbers_are_the_ones_of_the_checks_themselves():
    data = report.build()
    tools = listing(vilna_programs())
    for lang in LANGS:
        for name, row in data["requests"][lang].items():
            texts = list(REQUESTS[lang]) if name == "bench" else requests(lang, name)
            assert row["language"] == sum(mail_flow.language(t) == lang for t in texts)
            assert row["wants"] == sum(mail_flow.wants(tools, t) for t in texts)
            assert row["offered_stems"] == sum(report.offers_all(t, "stems") for t in texts)
            assert row["offered_bm25"] == sum(report.offers_all(t, "bm25") for t in texts)
        for key, row in data["replies"][lang].items():
            kind, which = key.split("_")
            texts = replies(lang, kind, wrong=which == "wrong")
            assert row["lang"] == sum(_lang_ok(t, lang) for t in texts)
    hit, missed = 0, {}
    for lang, lines in mail_flow.SAY.items():
        for key in lines:
            want = "ca" if lang == "ca@valencia" else lang
            if guess_language(shown(lang, key)) == want:
                hit += 1
            else:
                missed.setdefault(lang, []).append(key)
    assert data["say"]["hit"] == hit and data["say"]["missed"] == missed


def small_cases(tmp_path, text):
    path = tmp_path / "cases.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_report_lists_what_it_misses_and_what_matches_by_mistake(tmp_path):
    path = small_cases(
        tmp_path,
        """
[[forms]]
lang = "gl"
tool = "org.vilna.mcp.mail"
operation = "read_message"
words = ["ler", "zzzzz"]

[[overmatch]]
words = ["ler", "qqqqq"]
""",
    )
    got = report.forms_stats(report.load_cases(path))
    assert got["gl"] == {"n": 2, "hit": 1, "missed": ["read_message:zzzzz"]}
    assert got["overmatch"] == ["ler"]


def test_a_reply_that_no_word_tells_passes_the_draft_check_but_not_the_language_check(tmp_path):
    path = small_cases(
        tmp_path,
        """
[[reply]]
lang = "gl"
set = "dev"
text = "Xyzzy plugh"
""",
    )
    got = report.reply_stats(report.load_cases(path), "gl")
    assert got == {"dev_good": {"n": 1, "draft": 1, "lang": 0}}


@pytest.mark.parametrize(
    ("offered", "expected"),
    [
        (
            ("mail_list_messages", "mail_read_message", "calendar_create_event", "mail_save_draft"),
            True,
        ),
        (
            (
                "mail_search_messages",
                "mail_read_message",
                "calendar_create_event",
                "mail_save_draft",
            ),
            True,
        ),
        (("mail_read_message", "calendar_create_event", "mail_save_draft"), False),
        (("mail_list_messages", "calendar_create_event", "mail_save_draft"), False),
        (("mail_list_messages", "mail_read_message", "mail_save_draft"), False),
        (("mail_list_messages", "mail_read_message", "calendar_create_event"), False),
    ],
)
def test_all_four_functions_are_needed(monkeypatch, offered, expected):
    monkeypatch.setattr(pick, "offered_names", lambda tools, text=None: offered)
    assert report.offers_all("any", "stems") is expected


def test_the_report_writes_markdown_and_json(tmp_path, capsys):
    out, js = tmp_path / "r.md", tmp_path / "r.json"
    assert report.main(["--output", str(out), "--json", str(js)]) == 0
    text = out.read_text(encoding="utf-8")
    for heading in ("Steps 1-3", "Step 4", "Step 5", "Step 6", "Not counted offline"):
        assert heading in text
    assert json.loads(js.read_text(encoding="utf-8"))["say"]["n"] > 0
    assert report.main([]) == 0
    assert "| gl | bench | 2 |" in capsys.readouterr().out


def test_the_report_fails_clearly_on_a_missing_or_broken_phrases_file(tmp_path, capsys):
    assert report.main(["--cases", str(tmp_path / "none.toml")]) == 2
    broken = tmp_path / "broken.toml"
    broken.write_text("[[request]\n", encoding="utf-8")
    assert report.main(["--cases", str(broken)]) == 2
    empty = tmp_path / "empty.toml"
    empty.write_text("", encoding="utf-8")
    assert report.main(["--cases", str(empty)]) == 2
    assert "mail_gl_eu_report" in capsys.readouterr().err


def test_the_picker_choice_of_the_report_does_not_leak(monkeypatch):
    monkeypatch.delenv("GLOXI_TOOLS_PICKER", raising=False)
    report.offers_all(REQUESTS["gl"][0], "bm25")
    assert "GLOXI_TOOLS_PICKER" not in os.environ
    monkeypatch.setenv("GLOXI_TOOLS_PICKER", "stems")
    report.offers_all(REQUESTS["gl"][0], "bm25")
    assert os.environ["GLOXI_TOOLS_PICKER"] == "stems"


def test_the_rate_is_written_as_hits_over_total():
    assert report.rate(3, 12) == "3/12"
