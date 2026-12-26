# SPDX-License-Identifier: Apache-2.0
"""Performance, ReDoS and input-limit tests for the privacy gateway (D297).

All data here is synthetic: example.org addresses, the published test card
number, a specimen IBAN, and key-shaped strings built from pieces at run time.

The time bounds are loose on purpose (several times the measured time on a
loaded machine): they only separate linear work from quadratic or worse. A
slow call is stopped by a timer, so a regression fails instead of hanging.
Known slow cases are strict xfails with small inputs, so they finish in seconds.
"""

from __future__ import annotations

import signal
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest
from privacy_gateway import Masker, detect

MIB = 1 << 20
LIMIT_SECONDS = 10.0

EMAIL = "olena" + "." + "test" + "@" + "example.org"
PHONE = "+380" + " 67 " + "123 45 67"
CARD = "4111" + " 1111" * 3
IBAN = "UA21" + " 3223 1300 0002 6007 2335 6600 1"
FAKE_KEY = "sk" + "-" + "d297" + "x" * 28
VALUES = {"email": EMAIL, "phone": PHONE, "card": CARD, "iban": IBAN, "key": FAKE_KEY}


class TooSlow(Exception):
    """Raised by the timer when a call does not finish within its limit."""


@contextmanager
def time_limit(seconds: float) -> Iterator[None]:
    """Stop a call that runs longer than ``seconds`` (main thread only)."""
    armed = hasattr(signal, "SIGALRM") and threading.current_thread() is threading.main_thread()
    if not armed:
        yield
        return

    def on_alarm(signum: int, frame: object) -> None:
        raise TooSlow(f"no result after {seconds:.0f} seconds")

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def timed(fn: Callable[[], object], limit: float = LIMIT_SECONDS) -> float:
    started = time.perf_counter()
    with time_limit(limit):
        fn()
    return time.perf_counter() - started


def fill(unit: str, size: int) -> str:
    return (unit * (size // len(unit) + 1))[:size]


def mask_round_trip(text: str) -> tuple[str, bool]:
    masker = Masker()
    masked = masker.mask(text)
    return masked, masker.unmask(masked) == text


# --- 1 MiB: performance and resilience ------------------------------------------

PROSE = "The quick brown fox jumps over the lazy dog. Сьогодні гарна погода, підемо гуляти. "
DENSE = (
    "mail "
    + EMAIL
    + " card "
    + CARD
    + " iban "
    + IBAN
    + " tel "
    + PHONE
    + ' {"user": "u1", "n": 42} https://example.org/page?x=1 key '
    + FAKE_KEY
    + "\n"
)
PUNCT = ".- ,;:\"'()[]{}<>/|@#$%^&*!? \t"
UNICODE = (
    "Привіт, світе! \U0001f600\U0001f469\u200d\U0001f4bb e\u0301a\u0300 "
    "a\u200bb\u200c \u202eabc\u202c \u2066xyz\u2069 "
)

MEGABYTE_TEXTS = {
    "prose": fill(PROSE, MIB),
    "dense-structured": fill(DENSE, MIB),
    "punctuation": fill(PUNCT, MIB),
    "spaces": " " * MIB,
    "tabs": "\t" * MIB,
    "newlines": "\n" * MIB,
    "cyrillic": fill("Привіт світе, як справи сьогодні? ", MIB),
    "emoji": fill("\U0001f600\U0001f469\u200d\U0001f4bb ", MIB),
    "combining-marks": fill("e\u0301a\u0300o\u0302 ", MIB),
    "zero-width": fill("a\u200bb\u200cc\u200dd\ufeff ", MIB),
    "bidi": fill("\u202eabc\u202c \u2066xyz\u2069 ", MIB),
    "unicode-mixed": fill(UNICODE, MIB),
}


@pytest.mark.parametrize("name", list(MEGABYTE_TEXTS))
def test_one_megabyte_is_masked_and_restored_in_time(name: str) -> None:
    text = MEGABYTE_TEXTS[name]
    assert len(text) == MIB
    result: dict[str, object] = {}

    def run() -> None:
        masked, ok = mask_round_trip(text)
        result["masked"], result["ok"] = masked, ok

    elapsed = timed(run)
    assert elapsed < LIMIT_SECONDS, f"{name}: {elapsed:.2f}s"
    assert result["ok"], f"{name}: round trip changed the text"
    if name != "dense-structured":
        return
    masked = result["masked"]
    assert isinstance(masked, str)
    for value in (EMAIL, CARD, IBAN, FAKE_KEY):
        assert value not in masked, f"{value[:4]} stayed in the masked megabyte"


@pytest.mark.parametrize("base", ["prose", "dense-structured", "unicode-mixed", "punctuation"])
@pytest.mark.parametrize("kind", list(VALUES))
@pytest.mark.parametrize("position", ["start", "middle", "end"])
def test_value_anywhere_in_a_megabyte_is_hidden_and_restored(
    base: str, kind: str, position: str
) -> None:
    value = VALUES[kind]
    body = MEGABYTE_TEXTS[base]
    if position == "start":
        text = "contact " + value + " " + body
    elif position == "middle":
        half = MIB // 2
        text = body[:half] + " contact " + value + " " + body[half:]
    else:
        text = body + " contact " + value
    holder: dict[str, object] = {}

    def run() -> None:
        masker = Masker(strict=True)
        masked = masker.mask(text)
        holder["masked"] = masked
        holder["ok"] = masker.unmask(masked) == text

    elapsed = timed(run)
    assert elapsed < LIMIT_SECONDS
    masked = holder["masked"]
    assert isinstance(masked, str)
    assert value not in masked, f"{kind} at the {position} of {base} was not hidden"
    assert holder["ok"]


def test_one_megabyte_stream_round_trip_in_time() -> None:
    text = MEGABYTE_TEXTS["dense-structured"]
    masker = Masker()
    masked = masker.mask(text)
    holder: dict[str, str] = {}

    def run() -> None:
        chunks = (masked[i : i + 7] for i in range(0, len(masked), 7))
        holder["out"] = "".join(masker.unmask_stream(chunks))

    elapsed = timed(run)
    assert elapsed < LIMIT_SECONDS
    assert holder["out"] == text


# --- ReDoS probes: targeted near-matches, scaling --------------------------------

PROBES = {
    "email-long-local": lambda n: "a" * n + "@",
    "email-dotted-local": lambda n: "a." * (n // 2) + "@example",
    "email-domain-dots": lambda n: "a@" + "b." * (n // 2),
    "email-at-signs": lambda n: "@" * n,
    "email-local-chars-no-percent": lambda n: "a_+-" * (n // 4) + "@",
    "phone-plus-groups": lambda n: "+1 " * (n // 3),
    "phone-dashes": lambda n: "1-" * (n // 2),
    "phone-dots": lambda n: "1." * (n // 2),
    "phone-parentheses": lambda n: "(1" * (n // 2),
    "phone-nbsp": lambda n: "1\u00a0" * (n // 2),
    "iban-groups": lambda n: "UA21" + " 1234" * (n // 5),
    "iban-letters-digits": lambda n: "AB12" * (n // 4),
    "card-groups": lambda n: "4111 " * (n // 5),
    "card-dashes": lambda n: "4111-" * (n // 5),
    "digits-spaces": lambda n: "12 " * (n // 3),
    "url-password-colons": lambda n: "a://b:" + "c:" * (n // 2),
    "url-scheme-chars": lambda n: "a+.-" * (n // 4) + "://",
    "http-prefixes": lambda n: "http://" * (n // 7),
    "profile-domains": lambda n: "github.com/" * (n // 11),
    "profile-subdomains": lambda n: "a-." * (n // 3) + "t.me/",
    "profile-user-dots": lambda n: "t.me/" + "a." * (n // 2),
    "key-prefixes": lambda n: "sk-" * (n // 3),
    "jwt-dots": lambda n: "eyJ" + "a." * (n // 2),
    "bearer-spaces": lambda n: "bearer" + " " * n + "!",
    "pem-beginnings": lambda n: ("-" * 5 + "BEGIN " + "PRIVATE KEY" + "-" * 5) * (n // 27),
    "pem-dashes": lambda n: "-" * n + "BEGIN",
    "env-assignments": lambda n: "TOKEN=" * (n // 6),
    "env-names": lambda n: "A_" * (n // 2) + "=",
    "home-paths": lambda n: "/home/" * (n // 6),
    "windows-paths": lambda n: "C:\\\\Users\\\\" * (n // 10),
    "password-words": lambda n: "password " * (n // 9),
    "password-quotes": lambda n: "password " + '"' * n,
    "password-quoted-spaces": lambda n: 'password "' + "a " * (n // 2),
    "label-spaces": lambda n: "name:" + " " * n,
    "label-dashes": lambda n: "- " * (n // 2) + "name:",
    "labels-many-lines": lambda n: "address: " * (n // 9),
    "ipv6-colons": lambda n: "a:" * (n // 2),
    "ipv4-dots": lambda n: "1.1." * (n // 4),
    "nip-labels": lambda n: "NIP " * (n // 4),
    "nif-labels": lambda n: "NIF:" * (n // 4),
    "nir-spaces": lambda n: "1 23 " * (n // 5),
    "rodne-slashes": lambda n: "905101/" * (n // 7),
    "hex-run": lambda n: "abcdef0123456789" * (n // 16),
    "base64-run": lambda n: "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVph+/" * (n // 38),
    "formula-operators": lambda n: "1 + " * (n // 4),
    "brackets-open": lambda n: "[" * n,
    "brackets-nested": lambda n: "[" * (n // 2) + "]" * (n // 2),
    "tags-nested": lambda n: "<a>" * (n // 6) + "</a>" * (n // 6),
    "placeholder-heads": lambda n: "[EMAIL_" * (n // 7),
    "loose-placeholder-words": lambda n: "[" + "a " * (n // 2),
    "zero-width-digits": lambda n: "1\u200b" * (n // 2),
    "fullwidth": lambda n: "\uff41\uff20" * (n // 2),
}


@pytest.mark.parametrize("name", list(PROBES))
def test_redos_probe_scales_linearly(name: str) -> None:
    probe = PROBES[name]
    small, large = probe(5_000), probe(50_000)
    t_small = timed(lambda: Masker().mask(small))
    holder: dict[str, bool] = {}

    def run() -> None:
        _, ok = mask_round_trip(large)
        holder["ok"] = ok

    t_large = timed(run)
    assert holder["ok"], f"{name}: round trip changed the text"
    assert t_large < 5.0, f"{name}: {t_large:.2f}s for {len(large)} chars"
    # Ten times the input may take about ten times as long; quadratic growth gives ~100.
    assert t_large < 40 * max(t_small, 0.01), f"{name}: {t_small:.3f}s -> {t_large:.3f}s"


UNMASK_PROBES = {
    "open-brackets": lambda n: "[" * n,
    "open-brackets-words": lambda n: "[" + "ab " * (n // 3),
    "unclosed-placeholders": lambda n: "[EMAIL_" * (n // 7),
    "bare-names": lambda n: "EMAIL_" * (n // 6),
    "letters-underscores": lambda n: "a_" * (n // 2),
    "changed-placeholders": lambda n: "[Emial_1] " * (n // 10),
    "braces-words": lambda n: "{" + "ab " * (n // 3),
    "spaces-brackets": lambda n: "[ " * (n // 2),
    "long-kind": lambda n: "[" + "A" * n + "_",
    "digits": lambda n: "[a" + "1" * n,
}


@pytest.mark.parametrize("name", list(UNMASK_PROBES))
def test_unmask_probe_scales_linearly(name: str) -> None:
    masker = Masker()
    masker.mask(EMAIL)
    probe = UNMASK_PROBES[name]
    small, large = probe(5_000), probe(50_000)
    t_small = timed(lambda: (masker.unmask(small), masker.unresolved(small)))
    t_large = timed(lambda: (masker.unmask(large), masker.unresolved(large)))
    assert t_large < 5.0, f"{name}: {t_large:.2f}s for {len(large)} chars"
    assert t_large < 40 * max(t_small, 0.01), f"{name}: {t_small:.3f}s -> {t_large:.3f}s"


QUADRATIC_PERCENT = (
    "EMAIL_RE is (?<![\\w.+-])[A-Za-z0-9._%+-]+@ and domain: '%' may start a local part but is not "
    "in the look-behind, so on a long run of 'a%' every '%' starts a scan to the end of the "
    "run, which is quadratic"
)


@pytest.mark.xfail(strict=True, reason=QUADRATIC_PERCENT)
def test_percent_signs_in_email_near_match_stay_fast() -> None:
    text = "a%" * 25_000 + "@"  # 50 001 chars
    elapsed = timed(lambda: Masker().mask(text), limit=30.0)
    assert elapsed < 0.5, f"{elapsed:.2f}s for {len(text)} chars"


def test_stream_of_single_characters_is_linear() -> None:
    masker = Masker()
    masker.mask(EMAIL)
    small = "[EMAIL_1] " * 500
    large = "[EMAIL_1] " * 5_000
    t_small = timed(lambda: "".join(masker.unmask_stream(iter(small))))
    holder: dict[str, str] = {}

    def run() -> None:
        holder["out"] = "".join(masker.unmask_stream(iter(large)))

    t_large = timed(run)
    assert holder["out"] == (EMAIL + " ") * 5_000
    assert t_large < 40 * max(t_small, 0.01)


# --- known quadratic cases (strict xfail, small inputs) --------------------------

QUADRATIC_PLACEHOLDERS = (
    "Masker.mask compares every finding with every placeholder-like span "
    "(masking.py, the 'placed' filter and _reserve), which is quadratic when a text "
    "holds thousands of both"
)
QUADRATIC_KNOWN = (
    "Masker.mask builds a generator over all values hidden earlier in the conversation "
    "and detect() turns it into a frozenset on every call, which is quadratic over a "
    "conversation with thousands of distinct values"
)


@pytest.mark.xfail(strict=True, reason=QUADRATIC_PLACEHOLDERS)
@pytest.mark.parametrize(
    "unit",
    [
        "u@example.org [EMAIL_9]\n",
        "u@example.org {Email 9}\n",
        CARD + " [CARD_9] ",
    ],
)
def test_many_findings_next_to_many_placeholders_stay_fast(unit: str) -> None:
    text = unit * 8_000  # about 200-230 KiB
    elapsed = timed(lambda: Masker().mask(text), limit=30.0)
    assert elapsed < 2.0, f"{elapsed:.2f}s for {len(text)} chars"


@pytest.mark.xfail(strict=True, reason=QUADRATIC_KNOWN)
def test_many_turns_with_distinct_values_stay_fast() -> None:
    masker = Masker()

    def run() -> None:
        for i in range(16_000):
            masker.mask(f"hi u{i}@example.org")

    elapsed = timed(run, limit=30.0)
    assert elapsed < 3.0, f"{elapsed:.2f}s for 16000 turns"
    assert len(masker) == 16_000


@pytest.mark.xfail(strict=True, reason=QUADRATIC_KNOWN)
def test_many_messages_with_distinct_values_stay_fast() -> None:
    messages = [{"role": "user", "content": f"hi u{i}@example.org"} for i in range(16_000)]
    holder: dict[str, int] = {}

    def run() -> None:
        holder["n"] = len(Masker().mask_messages(messages))

    elapsed = timed(run, limit=30.0)
    assert elapsed < 3.0, f"{elapsed:.2f}s for 16000 messages"
    assert holder["n"] == 16_001


def test_many_turns_with_the_same_value_stay_fast() -> None:
    masker = Masker()

    def run() -> None:
        for _ in range(16_000):
            masker.mask("hi " + EMAIL)

    elapsed = timed(run, limit=30.0)
    assert elapsed < 3.0
    assert len(masker) == 1


# --- input limits and odd input --------------------------------------------------


def test_library_has_no_transport_or_body_limit() -> None:
    """The package is a library: no HTTP, JSON-RPC, decompression or size limit.

    Oversized text is processed, not rejected; this records that behaviour.
    """
    import privacy_gateway.detectors as detectors
    import privacy_gateway.masking as masking

    for module in (detectors, masking):
        names = set(vars(module))
        assert not names & {"http", "socket", "gzip", "zlib", "json", "urllib"}


@pytest.mark.parametrize("size_mib", [2, 5])
def test_oversized_text_is_processed_without_crash(size_mib: int) -> None:
    text = fill(PROSE, size_mib * MIB)
    holder: dict[str, bool] = {}

    def run() -> None:
        _, ok = mask_round_trip(text)
        holder["ok"] = ok

    elapsed = timed(run, limit=60.0)
    assert holder["ok"]
    assert elapsed < 10.0 * size_mib


def test_deeply_nested_brackets_in_text_are_processed() -> None:
    for depth in (200, 1_000, 10_000):
        text = '{"a":' * depth + '"' + EMAIL + '"' + "}" * depth
        masker = Masker()
        masked = masker.mask(text)
        assert EMAIL not in masked
        assert masker.unmask(masked) == text


def test_deeply_nested_message_content_is_left_alone() -> None:
    deep: object = "x"
    for _ in range(5_000):
        deep = [deep]
    messages = [{"role": "user", "content": deep}]
    out = Masker().mask_messages(messages)
    assert out[0]["content"] is deep


def test_giant_message_list_with_repeated_value_is_linear() -> None:
    messages = [{"role": "user", "content": "hi " + EMAIL} for _ in range(20_000)]
    holder: dict[str, list] = {}

    def run() -> None:
        holder["out"] = Masker().mask_messages(messages)

    elapsed = timed(run, limit=30.0)
    assert elapsed < 5.0
    assert len(holder["out"]) == 20_001  # plus the hint
    assert all(EMAIL not in m["content"] for m in holder["out"][1:])


def test_huge_single_field_line_is_processed() -> None:
    text = "address: " + "вул. " * 200_000
    elapsed = timed(lambda: Masker().mask(text))
    assert elapsed < LIMIT_SECONDS


@pytest.mark.parametrize(
    "text",
    [
        "\x00" + EMAIL + "\x00",
        EMAIL + "\x00",
        "a\ud800b " + EMAIL,
        "\udfff" + CARD + "\ud800",
        "\x01\x02 " + PHONE + " \x7f",
    ],
)
def test_nul_control_and_surrogate_characters_do_not_break_masking(text: str) -> None:
    masker = Masker(strict=True)
    masked = masker.mask(text)
    assert EMAIL not in masked and CARD not in masked and PHONE not in masked
    assert masker.unmask(masked) == text


@pytest.mark.parametrize("bad", [None, 123, b"abc", ["a"], {"a": 1}])
def test_non_text_input_raises_type_error(bad: object) -> None:
    with pytest.raises(TypeError):
        Masker().mask(bad)  # type: ignore[arg-type]


def test_invalid_utf8_bytes_are_rejected_not_misread() -> None:
    raw = b"mail \xff\xfe " + EMAIL.encode()
    with pytest.raises(UnicodeDecodeError):
        raw.decode("utf-8")
    text = raw.decode("utf-8", errors="replace")
    masker = Masker()
    masked = masker.mask(text)
    assert EMAIL not in masked
    assert masker.unmask(masked) == text


# --- round trip and leak resistance under load ----------------------------------


def test_many_distinct_values_in_a_megabyte_all_hidden_and_restored() -> None:
    lines = [f"user{i}@example.org" for i in range(5_000)]
    text = "\n".join(lines) + "\n" + fill(PROSE, MIB // 2)
    masker = Masker()
    holder: dict[str, str] = {}

    def run() -> None:
        holder["masked"] = masker.mask(text)

    elapsed = timed(run, limit=30.0)
    assert elapsed < LIMIT_SECONDS
    masked = holder["masked"]
    assert "@example.org" not in masked
    assert len(masker) == 5_000
    assert all(f"[EMAIL_{i}]" in masked for i in (1, 2_500, 5_000))
    assert masker.unmask(masked) == text


def test_placeholders_survive_adversarial_formatting_under_load() -> None:
    masker = Masker()
    values = [EMAIL, CARD, IBAN, PHONE, FAKE_KEY]
    masked = masker.mask(" | ".join(values))
    assert all(v not in masked for v in values)
    pieces = masked.split(" | ")
    assert len(pieces) == len(values)
    answer = fill(UNICODE, MIB // 2) + " " + " ".join(f"({p})." for p in pieces)
    answer += " " + fill(PUNCT, MIB // 2)
    holder: dict[str, str] = {}

    def run() -> None:
        holder["out"] = masker.unmask(answer)

    elapsed = timed(run, limit=30.0)
    assert elapsed < LIMIT_SECONDS
    out = holder["out"]
    for value in values:
        assert value in out
    assert masker.unresolved(answer) == []


def test_values_split_by_invisible_characters_in_a_megabyte_stay_hidden() -> None:
    split_email = "olena\u200b.test\u200c@example.org"
    body = fill(UNICODE, MIB)
    text = body[: MIB // 2] + " " + split_email + " " + body[MIB // 2 :]
    masker = Masker()
    holder: dict[str, str] = {}

    def run() -> None:
        holder["masked"] = masker.mask(text)

    elapsed = timed(run)
    assert elapsed < LIMIT_SECONDS
    assert "olena" not in holder["masked"]
    assert masker.unmask(holder["masked"]) == text


def test_detect_finds_every_kind_in_dense_megabyte() -> None:
    found = detect(MEGABYTE_TEXTS["dense-structured"], strict=True)
    kinds = {f.kind.value for f in found}
    assert {"EMAIL", "CARD", "IBAN", "PHONE", "SECRET"} <= kinds
