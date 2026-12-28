# SPDX-License-Identifier: Apache-2.0
"""The two official tables: what is asked for, how it is read, when it is due.

Both requests are fixed addresses with at most a date in them. The sum and the
currencies the person asked about never leave the computer.

ECB: euro reference rates, "1 EUR = rate units of the currency", published about
16:00 Frankfurt time on TARGET business days.
NBU: official hryvnia rates, "1 unit of the currency = rate UAH", one for every
calendar day.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

ECB = "ecb"
NBU = "nbu"
BASE = {ECB: "EUR", NBU: "UAH"}

ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
NBU_URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange"
HOSTS = frozenset({"www.ecb.europa.eu", "bank.gov.ua"})

FRANKFURT = ZoneInfo("Europe/Berlin")
KYIV = ZoneInfo("Europe/Kyiv")
# A little after "about 16:00", so that the new table is there.
ECB_DUE = time(16, 15)

CODE = re.compile(r"^[A-Z]{3}$")
# A table with fewer currencies than this is not the table we know.
MIN_CURRENCIES = 10
MAX_RATE = Decimal("1e12")


class BadTable(Exception):
    """The answer is not the table this program knows."""


@dataclass(frozen=True)
class Table:
    """One day's rates of one source, as published."""

    source: str
    day: date
    rates: Mapping[str, Decimal]


def url(source: str, now: datetime) -> str:
    if source == ECB:
        return ECB_URL
    return f"{NBU_URL}?date={now.astimezone(KYIV):%Y%m%d}&json"


def due_day(source: str, now: datetime) -> date:
    """The date the newest published table should carry at ``now``.

    TARGET holidays are not listed here: on such a day the ECB table is older
    than "due", and the client only asks again from time to time.
    """
    if source == NBU:
        return now.astimezone(KYIV).date()
    local = now.astimezone(FRANKFURT)
    day = local.date() if local.time() >= ECB_DUE else local.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def parse(source: str, raw: bytes, now: datetime) -> Table:
    table = _parse_ecb(raw) if source == ECB else _parse_nbu(raw)
    if len(table.rates) < MIN_CURRENCIES:
        raise BadTable("too few currencies")
    if table.day > now.astimezone(KYIV).date() + timedelta(days=1):
        raise BadTable("the date is in the future")
    return table


def rate(text: object) -> Decimal:
    """A positive, finite, ordinary number."""
    try:
        value = Decimal(str(text))
    except InvalidOperation as exc:
        raise BadTable("a rate is not a number") from exc
    if not value.is_finite() or value <= 0 or value > MAX_RATE or value < 1 / MAX_RATE:
        raise BadTable("a rate is out of range")
    return value


def _parse_ecb(raw: bytes) -> Table:
    # No document type, so no entities that grow without end; and no encoding in
    # which "<!" would not be these two bytes.
    if b"<!" in raw or b"\x00" in raw:
        raise BadTable("a document type is not expected")
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError, LookupError) as exc:
        raise BadTable("not XML") from exc
    days = [e for e in root.iter() if e.tag.endswith("Cube") and "time" in e.attrib]
    if len(days) != 1:
        raise BadTable("expected one day")
    try:
        day = date.fromisoformat(days[0].attrib["time"])
    except ValueError as exc:
        raise BadTable("no date") from exc
    rates: dict[str, Decimal] = {}
    for cube in days[0]:
        code = cube.attrib.get("currency", "")
        if not CODE.match(code) or code in rates:
            raise BadTable("an unexpected currency")
        rates[code] = rate(cube.attrib.get("rate"))
    return Table(ECB, day, rates)


def _parse_nbu(raw: bytes) -> Table:
    try:
        rows = json.loads(raw.decode("utf-8-sig"), parse_float=Decimal)
    except (ValueError, RecursionError) as exc:
        raise BadTable("not JSON") from exc
    if not isinstance(rows, list) or not rows:
        raise BadTable("no rates")
    rates: dict[str, Decimal] = {}
    days: set[date] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise BadTable("an unexpected row")
        code = row.get("cc")
        if not isinstance(code, str) or not CODE.match(code) or code in rates:
            raise BadTable("an unexpected currency")
        rates[code] = rate(row.get("rate"))
        try:
            days.add(datetime.strptime(str(row.get("exchangedate")), "%d.%m.%Y").date())
        except ValueError as exc:
            raise BadTable("no date") from exc
    if len(days) != 1:
        raise BadTable("expected one day")
    return Table(NBU, days.pop(), rates)
