# SPDX-License-Identifier: Apache-2.0
"""Convert a sum with the official tables, kept on this computer.

A table is fetched when a newer one should be out, and saved in the cache
directory. Without the network the saved one is used and the answer says so;
with neither there is no number, only ``available: false``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from vilna_mcp_rates import sources
from vilna_mcp_rates.sources import BASE, ECB, NBU, BadTable, Table

TIMEOUT = 10.0
MAX_BYTES = 512 * 1024
# How soon a source that did not give the due table is asked again.
RETRY = timedelta(hours=1)
# A rate this many days old gets a warning.
OLD_DAYS = 4

AMOUNT = re.compile(r"^\d{1,15}(\.\d{1,8})?$")
# Currencies whose smallest coin is the whole unit (ISO 4217).
WHOLE_UNITS = frozenset({"ISK", "JPY", "KRW"})

Fetch = Callable[[str], bytes]


class RatesError(Exception):
    """Bad arguments from the caller."""


class NoNetwork(Exception):
    """The address could not be read."""


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise NoNetwork("redirects are not followed")


def https_get(url: str, *, opener: urllib.request.OpenerDirector | None = None) -> bytes:
    """GET one of the two official hosts over https, at most ``MAX_BYTES``."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in sources.HOSTS:
        raise NoNetwork("only the two official https addresses are read")
    opener = opener or urllib.request.build_opener(_RefuseRedirects())
    request = urllib.request.Request(url, headers={"User-Agent": "VilnaOS-vilna-mcp-rates/0.1"})
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            body = response.read(MAX_BYTES + 1)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise NoNetwork("the request failed") from exc
    if len(body) > MAX_BYTES:
        raise NoNetwork("the answer is too large")
    return body


def cache_dir() -> Path | None:
    """systemd's CacheDirectory= of the unit; without it nothing is saved."""
    first = os.environ.get("CACHE_DIRECTORY", "").split(":")[0]
    return Path(first) if first else None


class Client:
    def __init__(
        self,
        fetch: Fetch = https_get,
        *,
        cache: Path | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.fetch = fetch
        self.cache = cache
        self.now = now
        self._tables: dict[str, tuple[Table, datetime]] = {}
        self._failed: dict[str, datetime] = {}

    def exchange_rate(self, amount: Any, from_currency: Any, to_currency: Any) -> dict[str, Any]:
        value = _amount(amount)
        source_code = _code(from_currency, "from_currency")
        target_code = _code(to_currency, "to_currency")
        if source_code == target_code:
            raise RatesError("the two currencies are the same")
        source = NBU if "UAH" in (source_code, target_code) else ECB
        table, saved = self._table(source)
        if table is None:
            return {"available": False, "reason": "no_data", "source": source}
        base = BASE[source]
        for code in (source_code, target_code):
            if code != base and code not in table.rates:
                return {
                    "available": False,
                    "reason": "unknown_currency",
                    "currency": code,
                    "source": source,
                }
        with localcontext() as context:
            context.prec = 40
            # ECB: units per euro. NBU: hryvnias per unit.
            a = table.rates.get(source_code, Decimal(1))
            b = table.rates.get(target_code, Decimal(1))
            result = value / a * b if source == ECB else value * a / b
        today = self.now().astimezone(sources.KYIV).date()
        return {
            "available": True,
            "amount": _plain(value),
            "from_currency": source_code,
            "to_currency": target_code,
            "result": _money(result, target_code),
            "source": source,
            "date": table.day.isoformat(),
            "rates": [
                {"currency": c, "base": base, "rate": _plain(table.rates[c])}
                for c in (source_code, target_code)
                if c != base
            ],
            "saved": saved,
            "old": (today - table.day).days > OLD_DAYS,
        }

    # -- the tables ---------------------------------------------------------

    def _table(self, source: str) -> tuple[Table | None, bool]:
        """The newest table there is, and whether a due update could not be fetched."""
        now = self.now()
        due = sources.due_day(source, now)
        held = self._tables.get(source) or self._load(source, now)
        if held:
            table, asked = held
            # Due or newer, or asked a short while ago and this was still all there was.
            if table.day >= due or timedelta(0) <= now - asked < RETRY:
                return table, False
        failed = self._failed.get(source)
        if failed is None or not timedelta(0) <= now - failed < timedelta(minutes=1):
            try:
                raw = self.fetch(sources.url(source, now))
                table = sources.parse(source, raw, now)
            except (NoNetwork, BadTable):
                self._failed[source] = now
            else:
                # An older table than the saved one is never taken in its place.
                if held and table.day < held[0].day:
                    table = held[0]
                self._failed.pop(source, None)
                self._tables[source] = (table, now)
                self._save(table, now)
                return table, False
        return (held[0], True) if held else (None, False)

    def _path(self, source: str) -> Path | None:
        return self.cache / f"{source}.json" if self.cache else None

    def _load(self, source: str, now: datetime) -> tuple[Table, datetime] | None:
        path = self._path(source)
        if path is None:
            return None
        try:
            if path.stat().st_size > MAX_BYTES:
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            table = Table(
                source,
                date.fromisoformat(data["date"]),
                {str(k): sources.rate(v) for k, v in data["rates"].items()},
            )
            asked = datetime.fromisoformat(data["asked"])
            if asked.tzinfo is None:
                return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError, BadTable, RecursionError):
            return None
        self._tables[source] = (table, asked)
        return table, asked

    def _save(self, table: Table, now: datetime) -> None:
        path = self._path(table.source)
        if path is None:
            return
        data = {
            "date": table.day.isoformat(),
            "asked": now.isoformat(),
            "rates": {k: str(v) for k, v in table.rates.items()},
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            os.replace(tmp, path)
        except OSError:
            pass  # the answer does not depend on the copy


def _amount(value: Any) -> Decimal:
    if not isinstance(value, str) or not AMOUNT.match(value.strip()):
        raise RatesError("amount must be a plain number such as 100 or 12.50")
    return Decimal(value.strip())


def _code(value: Any, field: str) -> str:
    text = value.strip().upper() if isinstance(value, str) else ""
    if not sources.CODE.match(text):
        raise RatesError(f"{field} must be a three-letter currency code such as USD")
    return text


def _plain(value: Decimal) -> str:
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _money(value: Decimal, code: str) -> str:
    step = Decimal(1) if code in WHOLE_UNITS else Decimal("0.01")
    rounded = value.quantize(step, rounding=ROUND_HALF_UP)
    if rounded == 0 and value != 0:
        # A very small sum is not shown as nothing: two significant figures.
        rounded = value.quantize(Decimal(1).scaleb(value.adjusted() - 1), rounding=ROUND_HALF_UP)
    return f"{rounded:f}"
