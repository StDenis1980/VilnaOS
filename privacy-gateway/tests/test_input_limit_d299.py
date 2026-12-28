# SPDX-License-Identifier: Apache-2.0
"""Input-size limit tests for the privacy gateway (D299).

All data here is synthetic: example.org addresses, the published test card
number, a specimen IBAN, and key-shaped strings built from pieces at run time.

The limit is proposed in the D299 delivery, section about proposed changes:
a new module privacy_gateway.limits and small changes in masking.py,
detectors.py and __init__.py."""

from __future__ import annotations

import logging
import time
import traceback
from pathlib import Path

import pytest

import privacy_gateway
from privacy_gateway import Masker, detect, limits

ENABLE = "VILNA_PRIVACY_INPUT_LIMIT"
MAX_BYTES = "VILNA_PRIVACY_MAX_INPUT_BYTES"
MIB = 1 << 20

EMAIL = "olena" + "." + "test" + "@" + "example.org"
EMAIL2 = "petro" + "." + "demo" + "@" + "example.org"
PHONE = "+380" + " 67 " + "123 45 67"
CARD = "4111" + " 1111" * 3
IBAN = "UA21" + " 3223 1300 0002 6007 2335 6600 1"
FAKE_KEY = "sk" + "-" + "d299" + "x" * 28
VALUES = [EMAIL, PHONE, CARD, IBAN, FAKE_KEY]
JOINED = " | ".join(VALUES)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENABLE, raising=False)
    monkeypatch.delenv(MAX_BYTES, raising=False)


def too_large() -> type[BaseException]:
    assert limits is not None
    return limits.InputTooLargeError


def bad_config() -> type[BaseException]:
    assert limits is not None
    return limits.InputLimitConfigError


def unmaskable() -> type[BaseException]:
    assert limits is not None
    return limits.UnmaskableContentError


def on(monkeypatch: pytest.MonkeyPatch, limit: int | str | None = None, flag: str = "1") -> None:
    monkeypatch.setenv(ENABLE, flag)
    if limit is None:
        monkeypatch.delenv(MAX_BYTES, raising=False)
    else:
        monkeypatch.setenv(MAX_BYTES, str(limit))


def sized(size: int, where: str = "middle", unit: str = "lorem ipsum ") -> str:
    """text of exactly ``size`` bytes with every test value at ``where``."""
    body = JOINED
    assert size >= len(body) + 2
    pad = (unit * (size // len(unit) + 1))[: size - len(body) - 2]
    if where == "start":
        text = body + " " + pad + " "
    elif where == "end":
        text = " " + pad + " " + body
    else:
        half = len(pad) // 2
        text = pad[:half] + " " + body + " " + pad[half:]
    assert len(text.encode("utf-8")) == size
    return text


def assert_hidden(masked: str) -> None:
    for value in VALUES:
        assert value not in masked
    assert "[EMAIL_1]" in masked


def error_text(exc: BaseException) -> str:
    return "".join(traceback.format_exception(exc)) + repr(exc) + str(exc)


def assert_no_leak(exc: BaseException) -> None:
    shown = error_text(exc)
    for value in VALUES:
        assert value not in shown
    assert "lorem ipsum" not in shown


# --- environment of the test run ------------------------------------------------


def test_package_under_test_is_this_worktree() -> None:
    # An rpm build tests the installed copy, so compare the code, not the path.
    assert privacy_gateway.__file__ is not None
    tested = Path(privacy_gateway.__file__).parent
    source = Path(__file__).resolve().parents[1] / "src" / "privacy_gateway"

    def modules(root: Path) -> dict[str, bytes]:
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*.py")}

    assert modules(source)
    assert modules(tested) == modules(source)


# --- flag off: today's behaviour stays ------------------------------------------


@pytest.mark.parametrize("flag", [None, "", "0", "false", "no", "off", " OFF "])
def test_flag_off_large_text_is_masked_as_before(
    monkeypatch: pytest.MonkeyPatch, flag: str | None
) -> None:
    if flag is not None:
        monkeypatch.setenv(ENABLE, flag)
    monkeypatch.setenv(MAX_BYTES, "10")  # ignored while the flag is off
    text = sized(2 * MIB)
    masker = Masker()
    masked = masker.mask(text)
    assert_hidden(masked)
    assert masker.unmask(masked) == text
    assert detect(text)


def test_flag_off_large_messages_are_masked_as_before() -> None:
    messages = [{"role": "user", "content": sized(MIB)}, {"role": "user", "content": sized(MIB)}]
    out = Masker().mask_messages(messages)
    assert all(EMAIL not in m["content"] for m in out)


def test_flag_off_non_text_message_content_is_left_as_before() -> None:
    deep: object = "x"
    for _ in range(100):
        deep = [deep]
    out = Masker().mask_messages([{"role": "user", "content": deep}])
    assert out[0]["content"] is deep


# --- flag on: boundary ----------------------------------------------------------


@pytest.mark.parametrize("where", ["start", "middle", "end"])
def test_exact_limit_passes_and_masks(monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    on(monkeypatch, 4096)
    text = sized(4096, where)
    masker = Masker()
    masked = masker.mask(text)
    assert_hidden(masked)
    assert masker.unmask(masked) == text


@pytest.mark.parametrize("where", ["start", "middle", "end"])
def test_limit_plus_one_byte_is_refused(monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    on(monkeypatch, 4096)
    text = sized(4097, where)
    with pytest.raises(too_large()) as info:
        Masker().mask(text)
    assert info.value.size == 4097
    assert info.value.limit == 4096
    assert_no_leak(info.value)


@pytest.mark.parametrize("flag", ["1", "true", "TRUE", "yes", "on", " On "])
def test_flag_on_values(monkeypatch: pytest.MonkeyPatch, flag: str) -> None:
    on(monkeypatch, 1000, flag=flag)
    with pytest.raises(too_large()):
        Masker().mask(sized(1001))
    assert EMAIL not in Masker().mask(sized(1000))


def test_default_limit_is_one_mib(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch)
    assert limits is not None and limits.DEFAULT_MAX_INPUT_BYTES == MIB
    text = sized(MIB)
    assert_hidden(Masker().mask(text))
    with pytest.raises(too_large()) as info:
        Masker().mask(sized(MIB + 1))
    assert info.value.limit == MIB


def test_refusal_is_a_value_error(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 100)
    with pytest.raises(ValueError):
        Masker().mask("x" * 101)


# --- bytes versus characters ----------------------------------------------------


@pytest.mark.parametrize(
    ("char", "width"),
    [("ї", 2), ("\u20ac", 3), ("\U0001f600", 4)],
)
def test_multibyte_characters_count_as_utf8_bytes(
    monkeypatch: pytest.MonkeyPatch, char: str, width: int
) -> None:
    limit = 600
    on(monkeypatch, limit)
    count = (limit - len(JOINED) - 2) // width
    exact = char * count + " " + JOINED + " "
    exact += "a" * (limit - len(exact.encode("utf-8")))
    assert len(exact.encode("utf-8")) == limit
    assert len(exact) < limit  # fewer characters than bytes
    assert_hidden(Masker().mask(exact))
    over = exact + char  # still fewer characters than the limit, more bytes
    assert len(over) < limit
    with pytest.raises(too_large()) as info:
        Masker().mask(over)
    assert info.value.size == limit + width


def test_many_multibyte_characters_under_char_limit_but_over_byte_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    on(monkeypatch, 1000)
    text = "\U0001f600" * 300 + " " + EMAIL  # 300 chars < 1000, 1200+ bytes
    assert len(text) < 1000
    with pytest.raises(too_large()):
        Masker().mask(text)


def test_lone_surrogates_are_counted_and_do_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 100)
    text = "\ud800" * 10 + " " + EMAIL
    assert EMAIL not in Masker().mask(text)
    with pytest.raises(too_large()):
        Masker().mask("\ud800" * 40 + EMAIL)


# --- mask_messages: one message versus all messages -----------------------------


def test_messages_total_at_limit_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 2000)
    system = "You are helpful."
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": sized(1000, "start")},
        {"role": "assistant", "content": sized(1000 - len(system), "end")},
    ]
    out = Masker().mask_messages(messages)
    assert all(EMAIL not in m["content"] for m in out)
    assert "[EMAIL_1]" in "".join(m["content"] for m in out)


def test_messages_total_over_limit_is_refused_even_if_each_is_small(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    on(monkeypatch, 2000)
    messages = [{"role": "user", "content": sized(1000)} for _ in range(3)]
    with pytest.raises(too_large()) as info:
        Masker().mask_messages(messages)
    assert info.value.size == 3000
    assert "together" in str(info.value)
    assert_no_leak(info.value)


def test_one_message_over_limit_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 2000)
    messages = [{"role": "user", "content": "hi"}, {"role": "user", "content": sized(2001)}]
    with pytest.raises(too_large()):
        Masker().mask_messages(messages)


def test_refusal_in_messages_leaves_masker_state_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    on(monkeypatch, 2000)
    masker = Masker()
    masker.mask("first " + EMAIL2)
    before = len(masker)
    messages = [
        {"role": "user", "content": "new " + EMAIL},
        {"role": "user", "content": sized(2001)},
    ]
    with pytest.raises(too_large()):
        masker.mask_messages(messages)
    assert len(masker) == before
    assert masker.mask(EMAIL2) == "[EMAIL_1]"
    assert masker.mask(EMAIL) == "[EMAIL_2]"


def test_messages_input_list_is_not_modified(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 2000)
    messages = [{"role": "user", "content": "mail " + EMAIL}]
    Masker().mask_messages(messages)
    assert messages == [{"role": "user", "content": "mail " + EMAIL}]


def test_messages_generator_works(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 2000)
    given = ({"role": "user", "content": "mail " + EMAIL} for _ in range(2))
    out = Masker().mask_messages(given)
    assert all(EMAIL not in m["content"] for m in out)


def test_hint_is_not_counted_against_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 300)
    out = Masker().mask_messages([{"role": "user", "content": sized(300)}], hint=True)
    assert out[0]["role"] == "system"  # hint added in front
    assert EMAIL not in out[1]["content"]


# --- nested, empty and non-string input -----------------------------------------


def test_empty_text_and_empty_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 10)
    assert Masker().mask("") == ""
    assert Masker().mask_messages([]) == []
    assert Masker().mask_messages([{"role": "assistant", "content": None}]) == [
        {"role": "assistant", "content": None}
    ]


@pytest.mark.parametrize("bad", [None, 123, b"abc", ["a"], {"a": 1}])
def test_non_text_mask_input_still_raises_type_error(
    monkeypatch: pytest.MonkeyPatch, bad: object
) -> None:
    on(monkeypatch, 10)
    with pytest.raises(TypeError):
        Masker().mask(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "content",
    [
        b"mail olena.test@example.org",
        ["mail " + EMAIL],
        ("mail " + EMAIL,),
        {"type": "text", "text": "mail " + EMAIL},
        42,
    ],
)
def test_non_text_message_content_is_refused_when_limit_is_on(
    monkeypatch: pytest.MonkeyPatch, content: object
) -> None:
    on(monkeypatch, 1000)
    messages = [{"role": "user", "content": "ok " + EMAIL2}, {"role": "user", "content": content}]
    with pytest.raises(unmaskable()) as info:
        Masker().mask_messages(messages)
    assert EMAIL not in error_text(info.value)
    assert EMAIL2 not in error_text(info.value)


def test_deeply_nested_message_content_is_refused_when_limit_is_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    on(monkeypatch, 1000)
    deep: object = "mail " + EMAIL
    for _ in range(5_000):
        deep = [deep]
    with pytest.raises(unmaskable()):
        Masker().mask_messages([{"role": "user", "content": deep}])


def test_message_that_is_not_a_mapping_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 1000)
    with pytest.raises((TypeError, AttributeError)):
        Masker().mask_messages(["mail " + EMAIL])  # type: ignore[list-item]


# --- invalid configuration ------------------------------------------------------


@pytest.mark.parametrize("value", ["0", "-1", "abc", "1.5", "1e6", "10 MiB", "\u0661\u0662", "+5"])
def test_invalid_limit_value_fails_closed(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    on(monkeypatch, value)
    with pytest.raises(bad_config()) as info:
        Masker().mask("small " + EMAIL)
    assert EMAIL not in error_text(info.value)
    with pytest.raises(bad_config()):
        Masker().mask_messages([{"role": "user", "content": "small"}])


@pytest.mark.parametrize("flag", ["2", "enabled", "maybe", "-1"])
def test_unknown_flag_value_fails_closed(monkeypatch: pytest.MonkeyPatch, flag: str) -> None:
    monkeypatch.setenv(ENABLE, flag)
    with pytest.raises(bad_config()):
        Masker().mask("small " + EMAIL)


def test_empty_limit_value_means_default(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, "")
    assert EMAIL not in Masker().mask("small " + EMAIL)
    with pytest.raises(too_large()):
        Masker().mask(sized(MIB + 1))


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "100"])
def test_invalid_constructor_limit(value: object) -> None:
    with pytest.raises(bad_config()):
        Masker(max_input_bytes=value)  # type: ignore[arg-type]


def test_constructor_limit_turns_limit_on_without_flag() -> None:
    masker = Masker(max_input_bytes=1000)
    text = sized(1000)
    assert_hidden(masker.mask(text))
    with pytest.raises(too_large()):
        masker.mask(sized(1001))


def test_constructor_limit_wins_over_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 10)
    masker = Masker(max_input_bytes=1000)
    assert EMAIL not in masker.mask(sized(500))


def test_environment_is_read_on_every_call(monkeypatch: pytest.MonkeyPatch) -> None:
    masker = Masker()
    text = sized(500)
    assert EMAIL not in masker.mask(text)
    on(monkeypatch, 100)
    with pytest.raises(too_large()):
        masker.mask(text)


# --- no leak on refusal ---------------------------------------------------------


def test_refusal_does_not_leak_to_logs_or_output(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    on(monkeypatch, 1000)
    text = sized(5000)
    with caplog.at_level(logging.DEBUG), pytest.raises(too_large()) as info:
        Masker().mask(text)
    assert_no_leak(info.value)
    captured = capsys.readouterr()
    for value in VALUES:
        assert value not in caplog.text
        assert value not in captured.out + captured.err


def test_refusal_does_not_change_masker_repr_or_state(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 1000)
    masker = Masker()
    masker.mask(EMAIL2)
    before = (len(masker), repr(masker))
    with pytest.raises(too_large()):
        masker.mask(sized(1001))
    assert (len(masker), repr(masker)) == before


def test_caller_cannot_get_unmasked_text_from_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 1000)
    text = sized(1001)
    result: object = None
    try:
        result = Masker().mask(text)
    except ValueError as exc:
        result = exc
    assert isinstance(result, too_large())
    assert result != text


# --- other entry points ---------------------------------------------------------


def test_detect_refuses_oversized_text(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, 1000)
    assert detect(sized(1000))
    with pytest.raises(too_large()) as info:
        detect(sized(1001))
    assert_no_leak(info.value)


@pytest.mark.parametrize("method", ["unmask", "conceal", "unresolved"])
def test_answer_methods_refuse_oversized_text(monkeypatch: pytest.MonkeyPatch, method: str) -> None:
    on(monkeypatch, 1000)
    masker = Masker()
    masker.mask(EMAIL)
    getattr(masker, method)("a" * 1000)
    with pytest.raises(too_large()):
        getattr(masker, method)("a" * 1001)


@pytest.mark.parametrize("method", ["unmask_stream", "conceal_stream"])
def test_streams_refuse_when_total_passes_limit(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    on(monkeypatch, 1000)
    masker = Masker()
    masked = masker.mask(EMAIL)
    chunks = ["a" * 400, "b" * 400, masked, "c" * 400]
    released: list[str] = []
    with pytest.raises(too_large()):
        for piece in getattr(masker, method)(iter(chunks)):
            released.append(piece)
    assert sum(len(p) for p in released) <= 1000
    ok = "".join(getattr(masker, method)(iter(["a" * 500, masked, "b" * 400])))
    assert ok


def test_errors_are_exported_from_package() -> None:
    for name in ("InputTooLargeError", "InputLimitConfigError", "UnmaskableContentError"):
        assert getattr(privacy_gateway, name) is getattr(limits, name)
        assert issubclass(getattr(privacy_gateway, name), ValueError)


def test_limit_check_is_cheap_for_large_text(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, MIB)
    text = sized(8 * MIB)
    started = time.perf_counter()
    with pytest.raises(too_large()):
        Masker().mask(text)
    assert time.perf_counter() - started < 2.0
