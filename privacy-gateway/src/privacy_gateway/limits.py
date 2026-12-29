# SPDX-License-Identifier: Apache-2.0
"""Optional input-size limit for the privacy gateway (D299).

The limit is off unless the environment variable VILNA_PRIVACY_INPUT_LIMIT
is on ("1", "true", "yes" or "on"), or a Masker is built with an explicit
max_input_bytes. When it is on, text larger than the limit is refused with
InputTooLargeError before anything is masked, so an oversized text is never
returned, masked or not. The size is counted in UTF-8 bytes. The limit itself
comes from VILNA_PRIVACY_MAX_INPUT_BYTES (default 1 MiB). A setting that
cannot be read is an error (InputLimitConfigError), never a silent "no limit".

Error messages carry sizes only, never the text that was refused.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from contextvars import ContextVar

ENABLE_ENV = "VILNA_PRIVACY_INPUT_LIMIT"
MAX_BYTES_ENV = "VILNA_PRIVACY_MAX_INPUT_BYTES"
DEFAULT_MAX_INPUT_BYTES = 1 << 20  # 1 MiB of UTF-8

# Set by a Masker while it masks, so detect() inside mask() uses that masker's
# own limit (for example one given as max_input_bytes) instead of the environment.
_ACTIVE: ContextVar[tuple[int | None] | None] = ContextVar("privacy_limit_active", default=None)

_ON = frozenset({"1", "true", "yes", "on"})
_OFF = frozenset({"", "0", "false", "no", "off"})


class InputTooLargeError(ValueError):
    """The text is larger than the input limit; nothing was masked or returned."""

    def __init__(self, size: int, limit: int, what: str = "input") -> None:
        super().__init__(
            f"{what} is {size} UTF-8 bytes, over the privacy gateway limit of "
            f"{limit} bytes; nothing was masked or returned"
        )
        self.size = size
        self.limit = limit


class InputLimitConfigError(ValueError):
    """The input-limit setting cannot be read; refused rather than left unlimited."""


class UnmaskableContentError(ValueError):
    """Message content that the masker cannot mask; refused rather than passed on."""


def check_limit_value(value: object, source: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InputLimitConfigError(f"{source} must be a positive whole number of bytes")
    return value


def limit_from_env(environ: Mapping[str, str] | None = None) -> int | None:
    """The limit in UTF-8 bytes, or None when the limit is off."""
    env = os.environ if environ is None else environ
    flag = env.get(ENABLE_ENV, "").strip().lower()
    if flag in _OFF:
        return None
    if flag not in _ON:
        raise InputLimitConfigError(
            f"{ENABLE_ENV} must be one of 1, true, yes, on, or 0, false, no, off"
        )
    raw = env.get(MAX_BYTES_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_MAX_INPUT_BYTES
    text = raw.strip()
    if not (text.isascii() and text.isdigit()):
        raise InputLimitConfigError(f"{MAX_BYTES_ENV} must be a positive whole number of bytes")
    return check_limit_value(int(text), MAX_BYTES_ENV)


def active_limit() -> int | None:
    """The limit for detect(): the calling masker's limit, else the environment."""
    active = _ACTIVE.get()
    if active is not None:
        return active[0]
    return limit_from_env()


def utf8_size(text: str) -> int:
    """Size of text in UTF-8 bytes; lone surrogates count as three bytes."""
    if text.isascii():
        return len(text)
    return len(text.encode("utf-8", "surrogatepass"))


def check_text(text: object, limit: int | None, what: str = "input") -> int:
    """Refuse text when it is larger than limit; return its size in bytes.

    A non-string is left to the caller, which raises its own TypeError.
    """
    if limit is None or not isinstance(text, str):
        return 0
    size = utf8_size(text)
    if size > limit:
        raise InputTooLargeError(size, limit, what)
    return size
