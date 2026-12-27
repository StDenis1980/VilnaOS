# SPDX-License-Identifier: Apache-2.0
import json
from datetime import UTC, datetime, timedelta

import pytest

from vilna_mcp_rates import sources
from vilna_mcp_rates.client import Client, NoNetwork, RatesError, https_get
from vilna_mcp_rates.server import Server

# Made-up rates in the shape of the two real answers.
ECB_CODES = ["USD", "JPY", "CZK", "DKK", "GBP", "HUF", "PLN", "RON", "SEK", "CHF", "ISK"]


def ecb(day="2026-12-24", usd="1.25"):
    rates = dict.fromkeys(ECB_CODES, "4")
    rates |= {"USD": usd, "PLN": "5", "JPY": "160"}
    cubes = "".join(f"<Cube currency='{c}' rate='{r}'/>" for c, r in rates.items())
    return (
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<gesmes:Envelope xmlns:gesmes='http://www.gesmes.org/xml/2002-08-01' "
        "xmlns='http://www.ecb.int/vocabulary/2002-08-01/eurofxref'>"
        f"<gesmes:subject>Reference rates</gesmes:subject><Cube><Cube time='{day}'>{cubes}"
        "</Cube></Cube></gesmes:Envelope>"
    ).encode()


def nbu(day="25.12.2026"):
    rates = dict.fromkeys(ECB_CODES, 2.0)
    rates |= {"EUR": 50.0, "USD": 40.0}
    return json.dumps(
        [{"cc": c, "rate": r, "exchangedate": day} for c, r in rates.items()]
    ).encode()


class Web:
    def __init__(self):
        self.asked = []
        self.down = False
        self.ecb, self.nbu = ecb(), nbu()

    def __call__(self, url):
        self.asked.append(url)
        if self.down:
            raise NoNetwork("down")
        return self.ecb if url == sources.ECB_URL else self.nbu


class Clock:
    def __init__(self, at="2026-12-25T10:00:00"):
        self.at = datetime.fromisoformat(at).replace(tzinfo=UTC)

    def __call__(self):
        return self.at


@pytest.fixture
def web():
    return Web()


@pytest.fixture
def clock():
    return Clock()


def client(web, clock, tmp_path=None):
    return Client(web, cache=tmp_path, now=clock)


def test_ecb_converts_through_the_euro_and_names_the_day_of_the_table(web, clock):
    out = client(web, clock).exchange_rate("100", "usd", "PLN")
    assert (out["result"], out["source"], out["date"]) == ("400.00", "ecb", "2026-12-24")
    assert out["rates"] == [
        {"currency": "USD", "base": "EUR", "rate": "1.25"},
        {"currency": "PLN", "base": "EUR", "rate": "5"},
    ]
    assert not out["saved"] and not out["old"]


def test_hryvnia_comes_from_the_nbu_in_both_directions(web, clock):
    both = client(web, clock)
    assert both.exchange_rate("1000", "UAH", "EUR")["result"] == "20.00"
    assert both.exchange_rate("10", "USD", "UAH")["result"] == "400.00"
    assert both.exchange_rate("10", "USD", "UAH")["source"] == "nbu"


def test_neither_the_sum_nor_the_currencies_leave_the_computer(web, clock):
    both = client(web, clock)
    both.exchange_rate("98765", "CHF", "SEK")
    both.exchange_rate("43210", "GBP", "UAH")
    assert web.asked == [sources.ECB_URL, f"{sources.NBU_URL}?date=20261225&json"]


def test_a_current_table_is_not_asked_for_again(web, clock, tmp_path):
    client(web, clock, tmp_path).exchange_rate("1", "USD", "EUR")
    clock.at += timedelta(hours=3)
    out = client(web, clock, tmp_path).exchange_rate("2", "USD", "EUR")
    assert out["result"] == "1.60" and len(web.asked) == 1


def test_offline_the_saved_table_is_used_and_called_saved(web, clock, tmp_path):
    client(web, clock, tmp_path).exchange_rate("1", "USD", "EUR")
    web.down = True
    clock.at += timedelta(days=7)
    out = client(web, clock, tmp_path).exchange_rate("10", "USD", "EUR")
    assert out["result"] == "8.00" and out["date"] == "2026-12-24"
    assert out["saved"] and out["old"]


def test_offline_at_the_weekend_fridays_table_is_not_called_saved(web, clock, tmp_path):
    web.ecb = ecb(day="2026-12-18")
    clock.at = datetime(2026, 12, 18, 18, tzinfo=UTC)
    client(web, clock, tmp_path).exchange_rate("1", "USD", "EUR")
    web.down = True
    clock.at = datetime(2026, 12, 20, 12, tzinfo=UTC)
    assert not client(web, clock, tmp_path).exchange_rate("1", "USD", "EUR")["saved"]


def test_offline_with_nothing_saved_there_is_no_number(web, clock, tmp_path):
    web.down = True
    out = client(web, clock, tmp_path).exchange_rate("1", "USD", "EUR")
    assert out == {"available": False, "reason": "no_data", "source": "ecb"}


def test_an_older_answer_does_not_replace_a_newer_saved_table(web, clock, tmp_path):
    client(web, clock, tmp_path).exchange_rate("1", "USD", "EUR")
    web.ecb = ecb(day="2026-12-01", usd="2")
    clock.at += timedelta(days=5)
    out = client(web, clock, tmp_path).exchange_rate("10", "USD", "EUR")
    assert out["date"] == "2026-12-24" and out["result"] == "8.00"


def test_a_currency_without_an_official_rate_is_said_so(web, clock):
    out = client(web, clock).exchange_rate("5", "KZT", "EUR")
    assert out["available"] is False and out["currency"] == "KZT"


def test_whole_units_and_tiny_sums(web, clock):
    both = client(web, clock)
    assert both.exchange_rate("1.01", "EUR", "JPY")["result"] == "162"
    assert both.exchange_rate("0.01", "JPY", "EUR")["result"] == "0.000063"


@pytest.mark.parametrize(
    "raw",
    [
        b"<!DOCTYPE x [<!ENTITY a 'aaaa'>]><x>&a;</x>",
        ecb().decode().encode("utf-16"),
        b"<html>maintenance</html>",
        ecb(usd="0"),
        ecb(usd="-1"),
        ecb(usd="NaN"),
        ecb(usd="1e400"),
        ecb(day="2030-01-01"),
        b"[" * 100_000,
        b"",
    ],
)
def test_a_broken_ecb_answer_gives_no_number(clock, raw):
    out = Client(lambda url: raw, now=clock).exchange_rate("1", "USD", "EUR")
    assert out["available"] is False


@pytest.mark.parametrize(
    "raw",
    [b"[]", b"{}", b"null", b"[1]", b"[" * 100_000, nbu(day="soon"), b"\xff\xfe"],
)
def test_a_broken_nbu_answer_gives_no_number(clock, raw):
    out = Client(lambda url: raw, now=clock).exchange_rate("1", "UAH", "EUR")
    assert out["available"] is False


@pytest.mark.parametrize(
    "args",
    [("1e9", "USD", "EUR"), ("-1", "USD", "EUR"), ("1", "US", "EUR"), ("1", "USD", "USD")],
)
def test_bad_arguments_are_refused(web, clock, args):
    with pytest.raises(RatesError):
        client(web, clock).exchange_rate(*args)
    assert not web.asked


@pytest.mark.parametrize(
    "url",
    [
        "http://www.ecb.europa.eu/x",
        "https://example.org/x",
        "https://www.ecb.europa.eu.example.org/x",
        "https://@bank.gov.ua/x",  # userinfo
        "file:///etc/passwd",
    ],
)
def test_only_the_two_official_addresses_are_read(url):
    with pytest.raises(NoNetwork):
        https_get(url)


def test_the_server_answers_a_call(web, clock):
    server = Server(client(web, clock))
    args = {"amount": "4", "from_currency": "EUR", "to_currency": "USD"}
    reply = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "exchange_rate", "arguments": args},
        }
    )
    assert reply["result"]["structuredContent"]["result"] == "5.00"
    assert server.call("exchange_rate", {})["isError"]
