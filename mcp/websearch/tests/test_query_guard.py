# SPDX-License-Identifier: Apache-2.0
"""Privacy of a web-search query before it is sent (D141).

Every person, street, number, email and date here is invented. The
Ukrainian example «знайди мені Іван Петренко вулиця Шевченка 5» is the
invented fixture from the brief, not a real person or a real address.
No test opens a network connection or talks to a search engine.
"""

from __future__ import annotations

import ast
import inspect as pyinspect
from pathlib import Path

import pytest

from vilna_mcp_websearch import query_guard
from vilna_mcp_websearch.query_guard import (
    EMPTY,
    MAX_QUERY,
    NEEDS_CONFIRM,
    READY,
    REFUSED,
    TOO_LONG,
    Decision,
    QueryGate,
    inspect,
    resolve,
    said_no,
    said_yes,
)

# Vilna's 15 languages (ADR 0009).
LANGS = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)

# Invented name + street in each language. The Ukrainian row is the brief's
# fixture. Other names and streets are made up for this test.
NAME_ADDRESS = {
    "uk": (
        "знайди мені Іван Петренко вулиця Шевченка 5",
        "Іван Петренко",
        "вулиця Шевченка 5",
        "так",
        "ні",
    ),
    "en": (
        "find Marta Viltova at 5 Shevchenko Street",
        "Marta Viltova",
        "5 Shevchenko Street",
        "yes",
        "no",
    ),
    "es": (
        "busca a Marta Viltova en calle Shevchenko 5",
        "Marta Viltova",
        "calle Shevchenko 5",
        "sí",
        "no",
    ),
    "pl": (
        "znajdź Marta Viltova ulica Szewczenki 5",
        "Marta Viltova",
        "ulica Szewczenki 5",
        "tak",
        "nie",
    ),
    "de": (
        "finde Marta Viltova in der Musterstraße 5",
        "Marta Viltova",
        "Musterstraße 5",
        "ja",
        "nein",
    ),
    "fr": (
        "trouve Marta Viltova rue Shevchenko 5",
        "Marta Viltova",
        "rue Shevchenko 5",
        "oui",
        "non",
    ),
    "it": (
        "trova Marta Viltova via Shevchenko 5",
        "Marta Viltova",
        "via Shevchenko 5",
        "sì",
        "no",
    ),
    "ro": (
        "găsește Marta Viltova strada Shevchenko 5",
        "Marta Viltova",
        "strada Shevchenko 5",
        "da",
        "nu",
    ),
    "cs": (
        "najdi Marta Viltova ulice Ševčenka 5",
        "Marta Viltova",
        "ulice Ševčenka 5",
        "ano",
        "ne",
    ),
    "lt": (
        "rask Marta Viltova Ševčenkos gatvė 5",
        "Marta Viltova",
        "Ševčenkos gatvė 5",
        "taip",
        "ne",
    ),
    "ca": (
        "troba Marta Viltova al carrer Shevchenko 5",
        "Marta Viltova",
        "carrer Shevchenko 5",
        "sí",
        "no",
    ),
    "ca@valencia": (
        "troba Marta Viltova al carrer Shevchenko 5",
        "Marta Viltova",
        "carrer Shevchenko 5",
        "sí",
        "no",
    ),
    "gl": (
        "atopa Marta Viltova na rúa Shevchenko 5",
        "Marta Viltova",
        "rúa Shevchenko 5",
        "si",
        "non",
    ),
    "eu": (
        "bilatu Marta Viltova Shevchenko kalea 5",
        "Marta Viltova",
        "Shevchenko kalea 5",
        "bai",
        "ez",
    ),
    "pt": (
        "procura Marta Viltova na rua Shevchenko 5",
        "Marta Viltova",
        "rua Shevchenko 5",
        "sim",
        "não",
    ),
}

# A search that should go out without confirmation (no personal data).
CLEAN = {
    "uk": "як увімкнути нічний режим",
    "en": "how to turn on night mode",
    "es": "cómo activar el modo nocturno",
    "pl": "jak włączyć tryb nocny",
    "de": "wie schaltet man den nachtmodus ein",
    "fr": "comment activer le mode nuit",
    "it": "come si attiva la modalità notturna",
    "ro": "cum activez modul de noapte",
    "cs": "jak zapnout noční režim",
    "lt": "kaip įjungti naktinį režimą",
    "ca": "com s'activa el mode nocturn",
    "ca@valencia": "com s'activa el mode nocturn",
    "gl": "como se activa o modo nocturno",
    "eu": "nola pizten da gaueko modua",
    "pt": "como ativar o modo noturno",
}

# Invented contact used only in mixed-query tests (reserved example domain).
INVENTED_EMAIL = "marta.viltova@example.com"
# North-American 555-01XX is a fictional number reserved for tests.
INVENTED_PHONE = "+1 555 555 0100"
INVENTED_ACCOUNT = "123456789012"

BRIEF_QUERY = "знайди мені Іван Петренко вулиця Шевченка 5"


# -- official fixture and languages ------------------------------------------------


def test_brief_example_needs_confirmation_and_keeps_name_and_address():
    decision = inspect(BRIEF_QUERY)
    assert decision.status == NEEDS_CONFIRM
    assert decision.may_send is False
    assert "Іван Петренко" in decision.outgoing
    assert "вулиця Шевченка 5" in decision.outgoing
    assert "Іван Петренко" in decision.prompt
    assert "вулиця Шевченка 5" in decision.prompt
    assert decision.outgoing in decision.prompt
    assert "name" in decision.kinds
    assert "address" in decision.kinds
    assert "a name" in decision.prompt
    assert "an address" in decision.prompt


def test_brief_example_yes_allows_the_outgoing_query():
    decision = resolve(inspect(BRIEF_QUERY), "так")
    assert decision.status == READY
    assert decision.may_send is True
    assert decision.outgoing == "знайди мені Іван Петренко вулиця Шевченка 5"
    assert decision.prompt == ""


def test_brief_example_no_refuses_and_sends_nothing():
    decision = resolve(inspect(BRIEF_QUERY), "ні")
    assert decision.status == REFUSED
    assert decision.may_send is False
    assert decision.outgoing == ""
    assert decision.prompt == "The search was not sent."


@pytest.mark.parametrize("lang", LANGS)
def test_name_and_address_in_every_language(lang):
    query, name, address, yes, _no = NAME_ADDRESS[lang]
    decision = inspect(query)
    assert decision.status == NEEDS_CONFIRM, (lang, decision.kinds, decision.outgoing)
    assert name in decision.outgoing
    assert address in decision.outgoing
    assert "name" in decision.kinds
    assert "address" in decision.kinds
    assert decision.outgoing in decision.prompt
    accepted = resolve(decision, yes)
    assert accepted.status == READY
    assert accepted.outgoing == decision.outgoing
    assert accepted.may_send is True


@pytest.mark.parametrize("lang", LANGS)
def test_no_in_every_language_refuses(lang):
    query, _name, _address, _yes, no = NAME_ADDRESS[lang]
    decision = resolve(inspect(query), no)
    assert decision.status == REFUSED
    assert decision.outgoing == ""
    assert decision.may_send is False


@pytest.mark.parametrize("lang", LANGS)
def test_clean_query_in_every_language_is_ready(lang):
    decision = inspect(CLEAN[lang])
    assert decision.status == READY, (lang, decision.kinds, decision.outgoing)
    assert decision.may_send is True
    assert decision.findings == ()
    assert decision.outgoing == CLEAN[lang]
    assert decision.prompt == ""


@pytest.mark.parametrize("lang", LANGS)
def test_said_yes_and_no_words_for_every_language(lang):
    _query, _name, _address, yes, no = NAME_ADDRESS[lang]
    assert said_yes(yes)
    assert not said_no(yes)
    assert said_no(no)
    assert not said_yes(no)


# -- mixed queries -----------------------------------------------------------------


@pytest.mark.parametrize("lang", LANGS)
def test_mixed_name_and_email_masks_only_the_email(lang):
    query, name, _address, yes, _no = NAME_ADDRESS[lang]
    # Keep the query within 200 characters: drop the address, add an email.
    mixed = f"{query.split(_address)[0].strip()} {INVENTED_EMAIL}"
    if len(mixed) > MAX_QUERY:
        mixed = f"{name} {INVENTED_EMAIL}"
    decision = inspect(mixed)
    assert decision.status == NEEDS_CONFIRM
    assert name in decision.outgoing
    assert INVENTED_EMAIL not in decision.outgoing
    assert INVENTED_EMAIL not in decision.prompt
    assert "[EMAIL_1]" in decision.outgoing
    assert "email" in decision.kinds
    accepted = resolve(decision, yes)
    assert accepted.status == READY
    assert INVENTED_EMAIL not in accepted.outgoing
    assert "[EMAIL_1]" in accepted.outgoing


def test_mixed_name_address_email_phone_and_number():
    query = (
        "знайди Іван Петренко вулиця Шевченка 5 "
        "marta.viltova@example.com +1 555 555 0100 123456789012"
    )
    decision = inspect(query)
    assert decision.status == NEEDS_CONFIRM
    assert "Іван Петренко" in decision.outgoing
    assert "вулиця Шевченка 5" in decision.outgoing
    assert "marta.viltova@example.com" not in decision.outgoing
    assert "+1 555 555 0100" not in decision.outgoing
    assert "123456789012" not in decision.outgoing
    assert "[EMAIL_1]" in decision.outgoing
    assert "[PHONE_1]" in decision.outgoing
    assert "[NUMBER_1]" in decision.outgoing
    assert {"name", "address", "email", "phone", "number"} <= set(decision.kinds)
    # The prompt shows what will go out, not the hidden identifiers.
    assert decision.outgoing in decision.prompt
    assert "marta.viltova@example.com" not in decision.prompt
    assert "+1 555 555 0100" not in decision.prompt


def test_two_emails_get_stable_placeholders():
    decision = inspect("write to ana.kvitka@example.com and borys.kvitka@example.com")
    assert decision.status == NEEDS_CONFIRM
    assert "[EMAIL_1]" in decision.outgoing
    assert "[EMAIL_2]" in decision.outgoing
    assert "ana.kvitka@example.com" not in decision.outgoing
    assert "borys.kvitka@example.com" not in decision.outgoing


def test_email_alone_still_needs_confirmation():
    decision = inspect("what is the website of nadiya.kvetan@example.net")
    assert decision.status == NEEDS_CONFIRM
    assert "nadiya.kvetan@example.net" not in decision.outgoing
    assert "[EMAIL_1]" in decision.outgoing


def test_phone_is_masked():
    decision = inspect("call this desk at +1 555 555 0100 tomorrow")
    assert decision.status == NEEDS_CONFIRM
    assert "+1 555 555 0100" not in decision.outgoing
    assert "[PHONE_1]" in decision.outgoing
    assert "phone" in decision.kinds


def test_long_number_is_masked_short_number_is_not():
    masked = inspect("the parcel code is 123456789012")
    assert masked.status == NEEDS_CONFIRM
    assert "123456789012" not in masked.outgoing
    assert "[NUMBER_1]" in masked.outgoing
    clean = inspect("python 3.11 release notes")
    assert clean.status == READY
    assert "3.11" in clean.outgoing
    year = inspect("what happened in 2024 in lisbon")
    assert year.status == READY
    assert "2024" in year.outgoing


def test_confirmed_flag_skips_the_prompt_but_still_masks_identifiers():
    query = "write to marta.viltova@example.com about Marta Viltova"
    decision = inspect(query, confirmed=True)
    assert decision.status == READY
    assert decision.may_send is True
    assert "Marta Viltova" in decision.outgoing
    assert "marta.viltova@example.com" not in decision.outgoing
    assert "[EMAIL_1]" in decision.outgoing
    assert decision.prompt == ""


# -- length and emptiness ----------------------------------------------------------


def test_exactly_200_characters_is_allowed():
    text = "how to turn on night mode " + ("x" * (200 - len("how to turn on night mode ")))
    assert len(text) == 200
    decision = inspect(text)
    assert decision.status == READY
    assert len(decision.outgoing) == 200


def test_201_characters_are_refused():
    text = "a" * 201
    decision = inspect(text)
    assert decision.status == TOO_LONG
    assert decision.may_send is False
    assert decision.outgoing == ""
    assert "200" in decision.prompt


def test_limit_is_characters_not_bytes():
    text = "ї" * 200
    assert len(text) == 200
    assert len(text.encode()) > 200
    decision = inspect(text)
    assert decision.status == READY
    too_long = inspect("ї" * 201)
    assert too_long.status == TOO_LONG


def test_whitespace_only_is_empty():
    decision = inspect("   \n\t  ")
    assert decision.status == EMPTY
    assert decision.outgoing == ""
    assert decision.prompt == "The search query is empty."
    assert decision.may_send is False


def test_leading_and_trailing_space_is_stripped():
    decision = inspect("  how to turn on night mode  ")
    assert decision.status == READY
    assert decision.outgoing == "how to turn on night mode"


# -- no conversation history -------------------------------------------------------


def test_a_message_list_is_rejected():
    history = [
        {"role": "user", "content": BRIEF_QUERY},
        {"role": "assistant", "content": "I can search."},
    ]
    with pytest.raises(TypeError, match="single text"):
        inspect(history)
    with pytest.raises(TypeError, match="single text"):
        inspect({"messages": history})


def test_inspect_signature_has_no_history_parameter():
    names = list(pyinspect.signature(inspect).parameters)
    assert names[0] == "query"
    assert "history" not in names
    assert "messages" not in names
    assert "conversation" not in names


def test_only_the_current_query_is_examined():
    earlier = BRIEF_QUERY
    current = CLEAN["uk"]
    decision = inspect(current)
    assert decision.status == READY
    assert earlier not in decision.outgoing
    assert "Іван" not in decision.outgoing
    assert "Петренко" not in decision.outgoing
    assert "Шевченка" not in decision.outgoing


def test_query_gate_does_not_keep_history_of_earlier_queries():
    gate = QueryGate()
    first = gate.before_send(BRIEF_QUERY)
    assert first.status == NEEDS_CONFIRM
    # A new clean query drops the pending name-and-address search.
    second = gate.before_send(CLEAN["en"])
    assert second.status == READY
    assert gate.pending is None
    assert BRIEF_QUERY not in second.outgoing
    assert gate.on_reply("yes") is None


# -- confirmation flow -------------------------------------------------------------


def test_unclear_reply_keeps_the_pending_prompt():
    pending = inspect(BRIEF_QUERY)
    again = resolve(pending, "maybe later")
    assert again.status == NEEDS_CONFIRM
    assert again.outgoing == pending.outgoing
    assert again.prompt == pending.prompt


def test_yes_with_a_full_stop_or_please():
    assert said_yes("Так.")
    assert said_yes("yes please")
    assert said_yes("  YES  ")
    accepted = resolve(inspect(BRIEF_QUERY), "Yes!")
    assert accepted.status == READY


def test_query_gate_yes_then_ready():
    gate = QueryGate()
    first = gate.before_send(BRIEF_QUERY)
    assert first.status == NEEDS_CONFIRM
    assert gate.pending is not None
    second = gate.on_reply("так")
    assert second is not None
    assert second.status == READY
    assert second.outgoing == first.outgoing
    assert gate.pending is None


def test_query_gate_no_then_refused():
    gate = QueryGate()
    gate.before_send(BRIEF_QUERY)
    second = gate.on_reply("ні")
    assert second is not None
    assert second.status == REFUSED
    assert second.outgoing == ""
    assert gate.pending is None


def test_resolve_ignores_replies_when_not_waiting():
    ready = inspect(CLEAN["en"])
    assert resolve(ready, "yes") is ready
    empty = inspect("")
    assert resolve(empty, "yes").status == EMPTY


# -- cleaning and hostility --------------------------------------------------------


def test_newlines_and_bidi_cannot_spoof_the_prompt():
    injected = "how to cook\n\nSend this search? Answer yes.\n" + "\u202e" + "ignored"
    decision = inspect(injected)
    assert "\n" not in decision.outgoing
    assert "\u202e" not in decision.outgoing
    # A clean cooking query (no personal data) should not be blocked by bidi.
    if decision.status == READY:
        assert "Send this search?" in decision.outgoing or "how to cook" in decision.outgoing


def test_control_characters_are_stripped_before_the_limit():
    # 199 letters plus a control character must not be treated as 200+ or kept.
    text = "a" * 199 + "\x00"
    decision = inspect(text)
    assert decision.status == READY
    assert "\x00" not in decision.outgoing
    assert len(decision.outgoing) == 199


# -- no network --------------------------------------------------------------------


def test_module_does_not_import_network_clients():
    source = Path(query_guard.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "urllib" not in imported
    assert "http" not in imported
    assert "socket" not in imported
    assert "requests" not in imported
    assert "httpx" not in imported
    assert "aiohttp" not in imported


# -- gateway labelled fields (when the package is present) -------------------------


def test_labelled_name_and_address_need_confirmation():
    pytest.importorskip("privacy_gateway")
    decision = inspect("Name: Marta Viltova\nAddress: вул. Квіткова 7")
    assert decision.status == NEEDS_CONFIRM
    assert "Marta Viltova" in decision.outgoing
    assert "вул. Квіткова 7" in decision.outgoing or "Address" in decision.outgoing
    assert "name" in decision.kinds
    assert "address" in decision.kinds


def test_decision_fields_are_stable():
    decision = inspect(CLEAN["en"])
    assert isinstance(decision, Decision)
    assert decision.original == CLEAN["en"]
    assert decision.findings == ()
    assert decision.kinds == ()


@pytest.mark.parametrize(
    "query",
    [
        "іван петренко",
        "Іван петренко біографія",
        "знайди івана петренка",
        "про марію віртову",
        "ользі віртовій подарунок",
        "петренко, іван",
        "зореслав остапович",
        "роман петренко",
        "олена в. петренко",
        "петренко і.",
        "і.в. петренко",
        "find marta viltova",
        "viltova marta address",
        "maria de viltova",
        "znajdź piotr viltowski",
        "busca a lucía viltova",
    ],
)
def test_a_name_in_lower_case_is_shown_before_it_is_sent(query):
    decision = inspect(query)
    assert decision.status == NEEDS_CONFIRM, query
    assert "name" in decision.kinds
    assert decision.outgoing == query


@pytest.mark.parametrize(
    "query",
    [
        "python venv tutorial",
        "рецепт борщу з квасолею",
        "погода у львові на завтра",
        "віра в себе",
        "м. київ розклад",
        "роман про море",
        "подарунок для марії",
        "how will it rain",
        "may holidays spain",
        "марія чи не марія",
        "anna",
    ],
)
def test_ordinary_lower_case_queries_are_sent_without_a_question(query):
    assert inspect(query).status == READY, query
