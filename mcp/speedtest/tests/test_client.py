# SPDX-License-Identifier: Apache-2.0
import pytest

from vilna_mcp_speedtest.client import (
    MAX_DOWNLOAD_MB,
    MB,
    Client,
    SpeedError,
    UrllibTransport,
    parse_server,
)

SERVER = "https://speed.example.org/backend"


class Fake:
    """Each request takes `step` seconds on the fake clock; downloads give a full chunk."""

    def __init__(self, clock, step=0.5, fail=None):
        self.clock, self.step, self.fail = clock, step, fail
        self.urls, self.posted = [], 0

    def get(self, url, *, timeout, max_bytes):
        self.urls.append(url)
        if self.fail:
            raise SpeedError(self.fail)
        self.clock.t += self.step
        return 4 * MB if "garbage" in url else 0

    def post(self, url, data, *, timeout):
        self.urls.append(url)
        self.posted += len(data)
        self.clock.t += self.step


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def run(step=0.5, fail=None, server=SERVER):
    clock = Clock()
    fake = Fake(clock, step, fail)
    return Client(server, transport=fake, clock=clock, env={}).run(), fake


def test_a_run_reports_all_three_measurements_and_the_data_used():
    out, _ = run()
    assert out["available"] and out["server_host"] == "speed.example.org"
    assert out["download_mbit_s"] > 0 and out["upload_mbit_s"] > 0 and out["ping_ms"] > 0
    assert out["data_used_mb"] > 0


def test_a_faster_link_gives_a_higher_download_speed():
    slow, _ = run(step=1.0)
    fast, _ = run(step=0.1)
    assert fast["download_mbit_s"] > slow["download_mbit_s"]


def test_traffic_is_capped_even_when_the_link_is_very_fast():
    out, fake = run(step=0.001)
    assert sum("garbage" in u for u in fake.urls) * 4 <= MAX_DOWNLOAD_MB
    assert out["data_used_mb"] < 60


def test_every_request_goes_to_the_one_server_and_carries_no_personal_data():
    _, fake = run()
    assert all(u.startswith(SERVER + "/") for u in fake.urls)
    assert all("@" not in u and "user" not in u for u in fake.urls)


def test_without_a_server_the_answer_is_an_honest_no():
    out, fake = run(server="")
    assert out["available"] is False and out["reason"] == "no_server" and fake.urls == []


def test_a_network_failure_is_an_honest_no_not_a_number():
    out, _ = run(fail="URLError")
    assert out["available"] is False and "download_mbit_s" not in out


@pytest.mark.parametrize(
    "raw",
    [
        "http://speed.example.org",
        "ftp://x.org",
        "https://user:pw@speed.example.org",
        "https://speed.example.org/?a=1",
        "https://speed.example.org:bad",
        "speed.example.org",
        "https:///x",
        None,
        5,
    ],
)
def test_server_urls_that_are_not_plain_https_are_refused(raw):
    assert parse_server(raw) is None


def test_the_environment_names_the_server():
    c = Client(env={"VILNA_SPEEDTEST_SERVER": "https://a.example.org/lib/"})
    assert c.server == ("https://a.example.org/lib", "a.example.org")


def test_the_transport_refuses_any_other_host_and_plain_http():
    t = UrllibTransport("speed.example.org")
    for url in ("https://evil.example.com/x", "http://speed.example.org/x"):
        with pytest.raises(SpeedError):
            t.get(url, timeout=1, max_bytes=10)
        with pytest.raises(SpeedError):
            t.post(url, b"", timeout=1)


def test_a_dead_dns_is_told_apart_from_a_dead_network():
    import socket
    import urllib.error

    from vilna_mcp_speedtest.client import failure_reason

    assert failure_reason(urllib.error.URLError(socket.gaierror(-2, "no name"))) == "dns"
    assert failure_reason(urllib.error.URLError(ConnectionRefusedError())) == "connect"
    assert failure_reason(urllib.error.URLError(TimeoutError())) == "timeout"
    out, _ = run(fail="dns")
    assert out["reason"] == "dns" and "DNS" in out["message"]


def test_the_result_says_how_long_a_hundred_megabytes_take_and_whether_it_is_slow():
    slow, _ = run(step=10.0)
    fast, _ = run(step=0.05)
    assert slow["quality"] == "slow" and fast["quality"] == "fast"
    assert slow["minutes_per_100_mb"] > fast["minutes_per_100_mb"] > 0
